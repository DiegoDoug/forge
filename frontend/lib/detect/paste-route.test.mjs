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

test("a key=value word holds only the value, under its own kind (regression)", () => {
  // Ship review: "token=<github token>" was held whole as a generic token, and
  // "db_url=<connection string>" was not held at all.
  const token = routePaste(`token=${GITHUB}`);
  assert.equal(token.kind, "secret");
  assert.deepEqual(token.secret, { label: "API key", name: "github-token", value: GITHUB });
  assert.equal(token.before, "token=");
  assert.equal(token.after, "");

  const db = routePaste(`set db_url=${POSTGRES} in prod`);
  assert.equal(db.kind, "secret");
  assert.equal(db.secret.value, POSTGRES);
  assert.equal(db.secret.name, "postgres-url");
  assert.equal(db.before, "set db_url=");
  assert.equal(db.after, " in prod");

  const quoted = routePaste(`api_key:"${STRIPE}"`);
  assert.equal(quoted.secret.value, STRIPE);
  assert.equal(quoted.before, 'api_key:"');
  assert.equal(quoted.after, '"');

  // URLs and ordinary key=value words stay text.
  assert.deepEqual(routePaste("https://example.com/some/long/path?query=value&other=1"), { kind: "text" });
  assert.deepEqual(routePaste("mode=production-readonly-replica"), { kind: "text" });
});

test("an id:secret credential is held whole, not split at the colon (regression)", () => {
  // Ship review: the id half was read as a key name and left in the note.
  const id = "aK3d9fLq" + "2Zx7Vb1N";
  const secret = "Mw8Rt5Yp0Hs4" + "Jc6GqE2uW9zX3vB7nL1";
  const pair = routePaste(`${id}:${secret}`);
  assert.equal(pair.kind, "secret");
  assert.equal(pair.secret.value, `${id}:${secret}`);
  assert.equal(pair.before, "");
  // A camelCase name is still a name.
  const named = routePaste(`apiKey=${secret}`);
  assert.equal(named.secret.value, secret);
  assert.equal(named.before, "apiKey=");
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

// --- Generated by the /gstack-ship coverage audit (2026-12-12) ---------------

test("CRLF, indented and export lines: markers land on each value and the rest of the paste is kept", async () => {
  // Value: protects=envValueSpans offsets for Windows line endings, leading blank lines, indentation, `export` and
  // spaces around `=`, plus replaceImported ignoring a row index it was not given; fails_when=spans are computed on the
  // trimmed text or with a \r\n-aware split (offsets drift by one per line), or a stale row index throws; why_new=the
  // existing marker tests use LF-only, unindented text starting at offset 0; seam=none; no_claim=multi-line quoted values.
  // Generated by the /gstack-ship coverage audit.
  const { replaceImported } = await import("./paste-route.ts");
  const text = `\r\n\r\n  export A_KEY=${GITHUB}\r\n   B_KEY = 'quoted'  \r\nC_KEY=${STRIPE}\r\n`;
  const route = routePaste(text);
  assert.equal(route.kind, "env");
  assert.deepEqual(
    route.rows.map(({ key, value }) => ({ key, value })),
    [
      { key: "A_KEY", value: GITHUB },
      { key: "B_KEY", value: "quoted" },
      { key: "C_KEY", value: STRIPE },
    ],
  );
  assert.deepEqual(route.rows.map((r) => text.slice(r.start, r.end)), [GITHUB, "'quoted'", STRIPE]);
  assert.equal(
    replaceImported(text, route.rows, [
      { row: 0, name: "A" },
      { row: 2, name: "C" },
      { row: 9, name: "not-a-row" },
    ]),
    "\r\n\r\n  export A_KEY=[secret: A]\r\n   B_KEY = 'quoted'  \r\nC_KEY=[secret: C]\r\n",
  );
});

test("each detected kind is stored in the vault under its own secret type", async () => {
  // Value: protects=secretTypeFor, which the held-paste chip uses as the vault type of a moved secret; fails_when=a label
  // routePaste emits is renamed or a case is dropped, so the secret is silently saved as "other" (or a JWT as an API
  // key); why_new=no unit or E2E test checks the stored type of a chip-moved secret; seam=none; no_claim=the env-import
  // table, which always stores env_var.
  // Generated by the /gstack-ship coverage audit.
  const { secretTypeFor } = await import("./paste-route.ts");
  const labelled = {
    [JWT]: "jwt_secret",
    [GITHUB]: "api_key",
    [POSTGRES]: "password",
    [PEM]: "ssh_key",
    "Zx8Qp2Lm9Rt4Vb7Nc1Kd6Wf3": "other",
  };
  for (const [value, type] of Object.entries(labelled)) {
    const route = routePaste(value);
    assert.equal(route.kind, "secret", value);
    assert.equal(secretTypeFor(route.secret.label), type, route.secret.label);
  }
  assert.equal(secretTypeFor("Something new"), "other");
});
