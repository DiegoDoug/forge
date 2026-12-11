import { test } from "node:test";
import assert from "node:assert/strict";

import { MAX_ROUTED_PASTE_CHARS, routePaste } from "./paste-route.ts";

// Credential-shaped fixtures are put together from pieces so secret
// scanners don't flag this file.
const GITHUB = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8";
const STRIPE = "sk" + "_live_" + "4eC39HqLyjWDarjtT1zdp7dc";
const POSTGRES = "postgres" + "ql://app:" + "s3cr3t-pw" + "@db.internal:5432/main";
const JWT =
  "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" + ".eyJzdWIiOiIxMjM0NTY3ODkwIn0" + ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c";
const PEM = ["-----BEGIN " + "PRIVATE KEY-----", "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC", "-----END " + "PRIVATE KEY-----"].join("\n");

test("ordinary text pastes as text", () => {
  for (const text of [
    "Remember to buy milk and eggs",
    "see src/components/notes/notes-board.tsx for details",
    "id 3f2504e0-4f89-41d3-9a0c-0305e82c3301 is the order",
    "useKnowledgeTagMutations and internationalization",
    "https://example.com/some/long/path?query=value&other=1",
    "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----",
    "",
  ]) {
    assert.deepEqual(routePaste(text), { kind: "text" }, text);
  }
});

test("a lone secret is held whole, named from its kind", () => {
  const route = routePaste(GITHUB);
  assert.equal(route.kind, "secret");
  assert.deepEqual(route.secret, { label: "API key", name: "github-token", value: GITHUB });
  assert.equal(route.before, "");
  assert.equal(route.after, "");
  assert.equal(routePaste(STRIPE).secret.name, "stripe-key");
  assert.equal(routePaste(JWT).secret.name, "jwt-token");
  assert.equal(routePaste(PEM).secret.name, "private-key");
});

test("a connection string moves only with a password", () => {
  const route = routePaste(POSTGRES);
  assert.equal(route.secret.name, "postgres-url");
  assert.equal(route.secret.label, "Connection string");
  assert.deepEqual(routePaste("redis://cache.internal:6379/0"), { kind: "text" });
});

test("mixed text moves only the secret span and keeps the rest", () => {
  const route = routePaste(`The prod DB is (${POSTGRES}), rotate monthly.`);
  assert.equal(route.kind, "secret");
  assert.equal(route.secret.value, POSTGRES);
  assert.equal(route.before, "The prod DB is (");
  assert.equal(route.after, "), rotate monthly.");
});

test("a high-entropy token needs letters and digits", () => {
  assert.equal(routePaste("token: Zx8Qp2Lm9Rt4Vb7Nc1Kd6Wf3").kind, "secret");
  assert.equal(routePaste("token: Zx8Qp2Lm9Rt4Vb7Nc1Kd6Wf3").secret.name, "secret");
});

test("a .env block opens the review table", () => {
  const text = "# app\nDATABASE_URL=" + POSTGRES + "\nDEBUG=false\n";
  const route = routePaste(text);
  assert.equal(route.kind, "env");
  assert.deepEqual(
    route.rows.map(({ key, value }) => ({ key, value })),
    [
      { key: "DATABASE_URL", value: POSTGRES },
      { key: "DEBUG", value: "false" },
    ],
  );
  // Each row knows where its value sits, so its marker can go there.
  assert.deepEqual(route.rows.map((r) => text.slice(r.start, r.end)), [POSTGRES, "false"]);
  assert.equal(routePaste("API_TOKEN=abc").kind, "env");
  // A lower-case single assignment is just text.
  assert.deepEqual(routePaste("x=1"), { kind: "text" });
});

test("several secrets in one paste open the review table with unique names", () => {
  const route = routePaste(`keys: ${GITHUB} and ${STRIPE} and ${"gh" + "p_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2"}`);
  assert.equal(route.kind, "env");
  assert.deepEqual(
    route.rows.map((r) => r.key),
    ["github-token", "stripe-key", "github-token-2"],
  );
});

test("a huge paste goes in as text", () => {
  assert.deepEqual(routePaste(`${GITHUB} ${"a".repeat(MAX_ROUTED_PASTE_CHARS)}`), { kind: "text" });
});

test("imported values are replaced by their vault markers; skipped ones stay", async () => {
  const { replaceImported, vaultMarker } = await import("./paste-route.ts");
  assert.equal(vaultMarker("db"), "[secret: db]");
  const text = `A=${GITHUB}\nB=${STRIPE}\nC=plain`;
  const route = routePaste(text);
  assert.equal(route.kind, "env");
  assert.equal(
    replaceImported(text, route.rows, [
      { row: 0, name: "A" },
      { row: 1, name: "stripe" },
    ]),
    "A=[secret: A]\nB=[secret: stripe]\nC=plain",
  );
});

test("a marker replaces only its own value, not other text equal to it (regression)", async () => {
  const { replaceImported } = await import("./paste-route.ts");
  // Short and repeated values: a global find-and-replace would rewrite the
  // key HOST_4_URL and point SSL's line at DEBUG's secret.
  const text = `export WORKERS=4\nHOST_4_URL=x\n\n# flags\nDEBUG=true\nSSL="true"`;
  const route = routePaste(text);
  assert.equal(route.kind, "env");
  assert.equal(
    replaceImported(text, route.rows, [
      { row: 0, name: "WORKERS" },
      { row: 2, name: "DEBUG" },
      { row: 3, name: "SSL" },
    ]),
    "export WORKERS=[secret: WORKERS]\nHOST_4_URL=x\n\n# flags\nDEBUG=[secret: DEBUG]\nSSL=[secret: SSL]",
  );

  // Several secrets in prose: each marker goes where its secret was.
  const prose = `old ${GITHUB}, new ${STRIPE} (and ${GITHUB} again)`;
  const spans = routePaste(prose);
  assert.equal(spans.kind, "env");
  assert.equal(
    replaceImported(prose, spans.rows, [{ row: 1, name: "stripe" }]),
    `old ${GITHUB}, new [secret: stripe] (and ${GITHUB} again)`,
  );
});
