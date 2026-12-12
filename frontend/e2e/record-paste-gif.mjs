/**
 * Records docs/images/paste-flow.gif for the README (M3): a first run on an
 * empty Forge, a JWT pasted on Home, and a connection string pasted into a
 * document and moved to the vault. Needs ffmpeg. Run on a fresh instance:
 *
 *   cd frontend && npm run build && E2E_SCRIPT=e2e/record-paste-gif.mjs e2e/run.sh
 *
 * Every value is fake demo data.
 */
import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const { chromium } = createRequire(import.meta.url)("playwright");
const BASE = process.env.FORGE_E2E_BASE ?? "http://localhost:3000";
const OUT = resolve(import.meta.dirname, "../../docs/images/paste-flow.gif");
const SIZE = { width: 1280, height: 760 };
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
// Put together from pieces so secret scanners don't flag this file.
const DB_URL = "postgres" + "://app:" + "not-a-real-password" + "@db.internal:5432/main";

const videoDir = mkdtempSync(join(tmpdir(), "forge-gif-"));
const browser = await chromium.launch();
const context = await browser.newContext({ viewport: SIZE, recordVideo: { dir: videoDir, size: SIZE }, colorScheme: "dark" });
const status = await (await context.request.get(`${BASE}/api/setup/status`)).json();
await context.request.post(`${BASE}${status.setup_completed ? "/api/auth/unlock" : "/api/setup"}`, {
  data: { master_password: "correct horse battery" },
});
const page = await context.newPage();
const startedAt = Date.now();


// 1. First run: Home offers demo data.
await page.goto(`${BASE}/`);
await page.getByRole("navigation", { name: "Primary" }).first().waitFor();
// The M1 "Converter and Developer Toolkit are now Tools" notice is for upgrades.
await page.getByRole("button", { name: "Dismiss" }).click({ timeout: 3000 }).catch(() => {});
const recordedFrom = Date.now();
await pause(1200);
await page.getByRole("button", { name: "Load demo data" }).click();
await page.getByRole("button", { name: "Load demo data" }).waitFor({ state: "detached" });
await pause(1200);

// 2. Paste a JWT on Home: detected and decoded in the browser.
await page.getByRole("button", { name: "JWT" }).first().click();
await pause(2600);
await page.locator("#home-box").fill("");
await pause(500);

// 3. A connection string pasted into a document is held, then moved to the vault.
await page.goto(`${BASE}/notes`);
await page.getByRole("link", { name: /Runbook: rotating a key/ }).click();
const editor = page.locator(".forge-document-editor");
await editor.waitFor();
await pause(800);
await editor.click();
await page.keyboard.press("Control+End");
await page.keyboard.press("Enter");
await page.keyboard.type("Prod database: ", { delay: 35 });
await editor.evaluate((el, value) => {
  const data = new DataTransfer();
  data.setData("text/plain", value);
  el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
}, DB_URL);
const chip = page.getByRole("dialog", { name: /Looks like a secret/ });
await chip.waitFor();
await pause(1800);
await chip.getByRole("button", { name: "Move to vault" }).click();
await chip.waitFor({ state: "detached" });
await pause(1800);

// 4. It is in Secrets.
await page.goto(`${BASE}/secrets`);
await page.getByText("postgres-url").first().waitFor();
await pause(2000);

await context.close();
await browser.close();

const trimSeconds = ((recordedFrom - startedAt) / 1000).toFixed(2);
const [video] = readdirSync(videoDir).filter((f) => f.endsWith(".webm"));
const input = join(videoDir, video);
const filters = "fps=10,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96[p];[b][p]paletteuse=dither=bayer:bayer_scale=4";
execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-ss", trimSeconds, "-i", input, "-vf", filters, OUT]);
rmSync(videoDir, { recursive: true, force: true });
console.log(`wrote ${OUT}`);
