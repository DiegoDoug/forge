// Fixture tests for detect() (docs/designs/forge-front-door.md, M1): `npm test`.
// Each fixture asserts the full ranked order of candidate kinds.

import assert from "node:assert/strict";
import { test } from "node:test";

import { MAX_DETECT_CHARS, detect, isSensitiveInput } from "./detect.ts";
import { HIGH_ENTROPY_MIN_BITS, HIGH_ENTROPY_MIN_LENGTH, isHighEntropyToken, shannonBits } from "./parsers.ts";

const NOW = new Date("2026-12-08T12:00:00Z");
const b64url = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
const JWT = `${b64url({ alg: "HS256", typ: "JWT" })}.${b64url({ sub: "42", exp: 1_765_368_000 + 86_400 * 365 })}.c2lnbmF0dXJl`;
const EXPIRED_JWT = `${b64url({ alg: "RS256" })}.${b64url({ sub: "42", exp: 1_700_000_000 })}.c2ln`;
const PEM = "-----BEGIN PUBLIC KEY-----\nMFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEexample0123456789abcdefABCDEF==\n-----END PUBLIC KEY-----";
// Credential-shaped fixtures are assembled from pieces so no literal in this
// file looks like a real key or a DB URL with a password to secret scanners.
const j = (...parts) => parts.join("");
const KEY_LABEL = j("PRIVATE", " KEY");
const PG_URL = j("postgres", "://app:", "s3cret", "@db.internal:5432/forge");
const PRIVATE_PEM = j("-----BEGIN ", KEY_LABEL, "-----\nMIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQg\n-----END ", KEY_LABEL, "-----");

const kinds = (input) => detect(input, NOW).candidates.map((c) => c.kind);

const FIXTURES = [
  // strict formats
  ["JWT", JWT, ["jwt", "text"]],
  ["expired JWT", EXPIRED_JWT, ["jwt", "text"]],
  ["JWT with surrounding spaces", `  ${JWT}\n`, ["jwt", "text"]],
  ["PEM public key", PEM, ["pem", "text"]],
  ["PEM private key", PRIVATE_PEM, ["pem", "text"]],
  ["cron every 15 minutes", "*/15 * * * *", ["cron", "text"]],
  ["cron weekdays", "0 9 * * 1-5", ["cron", "text"]],
  ["cron macro", "@daily", ["cron", "text"]],
  ["cron names", "5 4 * * SUN", ["cron", "text"]],
  ["UUID v4", "550e8400-e29b-41d4-a716-446655440000", ["uuid", "text"]],
  ["UUID uppercase", "550E8400-E29B-41D4-A716-446655440000", ["uuid", "text"]],
  ["postgres URL", j(PG_URL, "?sslmode=require"), ["connection", "text"]],
  ["redis URL without user", "redis://cache:6379/0", ["connection", "text"]],
  ["mongodb+srv URL", j("mongodb+srv", "://u:", "p@cluster0.example.net/app"), ["connection", "text"]],
  [".env block", "DATABASE_URL=postgres://x\nAPI_KEY=abc\n# comment\nexport DEBUG=1", ["env", "text"]],
  [".env single upper line", "SECRET_KEY=abc", ["env", "text"]],
  ["Unix seconds", "1700000000", ["timestamp", "json", "text"]],
  ["Unix milliseconds", "1700000000000", ["timestamp", "json", "text"]],
  ["ISO 8601", "2026-12-08T10:00:00Z", ["timestamp", "text"]],
  ["ISO date only", "2026-12-08", ["timestamp", "text"]],
  ["JSON object", '{"hello": "world", "n": [1, 2]}', ["json", "text"]],
  ["JSON array", "[1, 2, 3]", ["json", "text"]],
  ["small integer", "42", ["json", "text"]],
  // encodings
  ["base64 text", "aGVsbG8gd29ybGQ=", ["base64", "text"]],
  ["base64 unpadded", "aGVsbG8gd29ybGQ", ["base64", "text"]],
  ["hex bytes", "deadbeefcafebabe", ["hex", "text"]],
  ["0x hex", "0x48656c6c6f2c20776f726c64", ["hex", "text"]],
  ["SHA-256 hex", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", ["hex", "text"]],
  ["URL-encoded", "hello%20world%21%3F", ["url-encoded", "text"]],
  ["URL query", "q=a%26b&x=%2Fpath", ["url-encoded", "text"]],
  // plain text and ambiguous
  ["sentence", "hello world", ["text"]],
  ["word", "forge", ["text"]],
  ["API key", "sk-abcdefghijklmnopqrstuvwx", ["text"]],
  ["GitHub token", j("gh", "p_", "0123456789abcdefABCDEF0123456789abcd"), ["text"]],
  ["three numbers", "1 2 3", ["text"]],
  ["five words", "the quick brown fox jumps", ["text"]],
  ["prose with equals", "a = b is an equation", ["text"]],
  ["lowercase assignment", "x=1", ["text"]],
  ["markdown", "# Title\n\nSome *text* here.", ["text"]],
  ["JSON-ish broken", '{"a": 1,}', ["json", "text"]],
];

for (const [name, input, expected] of FIXTURES) {
  test(`ranks ${name}`, () => {
    assert.deepEqual(kinds(input), expected);
  });
}

test("JWT answer shows decoded header and payload, signature masked", () => {
  const [jwt] = detect(JWT, NOW).candidates;
  assert.equal(jwt.label, "JWT");
  assert.match(jwt.fact, /^HS256 · expires in /);
  assert.equal(jwt.sensitive, true);
  assert.deepEqual(JSON.parse(jwt.fields[1].value), { sub: "42", exp: 1_765_368_000 + 86_400 * 365 });
  const signature = jwt.fields.find((f) => f.label === "Signature");
  assert.equal(signature.sensitive, true);
});

test("expired JWT says so", () => {
  assert.match(detect(EXPIRED_JWT, NOW).candidates[0].fact, /^RS256 · expired .* ago$/);
});

test("connection string masks the password", () => {
  const [conn] = detect(PG_URL, NOW).candidates;
  assert.deepEqual(
    conn.fields.map((f) => [f.label, f.value, Boolean(f.sensitive)]),
    [
      ["Scheme", "postgres", false],
      ["User", "app", false],
      ["Password", "s3cret", true],
      ["Host", "db.internal", false],
      ["Port", "5432", false],
      ["Database", "forge", false],
    ],
  );
});

test(".env values are all sensitive", () => {
  const [env] = detect("A_KEY=one\nB_KEY=two", NOW).candidates;
  assert.equal(env.fact, "2 variables");
  assert.ok(env.fields.every((f) => f.sensitive));
});

test("cron answer is plain language", () => {
  assert.equal(detect("*/15 * * * *", NOW).candidates[0].fact, "Every 15 minutes");
  assert.equal(detect("0 9 * * 1-5", NOW).candidates[0].fact, "At 09:00, on Monday through Friday");
  assert.equal(detect("30 2 1 * *", NOW).candidates[0].fact, "At 02:30, on day 1 of the month");
  assert.equal(detect("0 0 L * *", NOW).candidates[0].kind, "cron");
  assert.match(detect("0 0 L * *", NOW).candidates[0].fact, /last day of the month/);
  assert.match(detect("*/10 * * * * *", NOW).candidates[0].fact, /second/i);
});

// The most common malformations give {position, expected, got} and a message.
const ERRORS = [
  ["0 0 32 * *", "cron", { position: 3, expected: "1–31", got: "32" }, "cron field 3 (day of month): 32 is outside 1–31"],
  ["61 * * * *", "cron", { position: 1, expected: "0–59", got: "61" }, "cron field 1 (minute): 61 is outside 0–59"],
  ["0 24 * * *", "cron", { position: 2, expected: "0–23", got: "24" }, "cron field 2 (hour): 24 is outside 0–23"],
  ["0 0 1 13 *", "cron", { position: 4, expected: "1–12", got: "13" }, "cron field 4 (month): 13 is outside 1–12"],
  ["0 0 * * 8", "cron", { position: 5, expected: "0–7", got: "8" }, "cron field 5 (day of week): 8 is outside 0–7"],
  ["*/0 * * * *", "cron", { position: 1, expected: "a step of 1 or more", got: "0" }, "cron field 1 (minute): a step of 0 never runs"],
  ["10-5 * * * *", "cron", { position: 1, expected: "a range that goes up", got: "10-5" }, "cron field 1 (minute): range 10-5 goes backwards"],
  ["0 0 31 2 *", "cron", { position: 3, expected: "a day the chosen months have", got: "31" }, "cron field 3 (day of month): day 31 never comes in February"],
  ['{"a": 1,}', "json", { position: 9 }, null],
  ['{"a": }', "json", { position: 7 }, null],
  ["eyJhbGciOiJIUzI1NiJ9.bm90IGpzb24.sig", "jwt", { position: 2, expected: "segment 2 (payload) as a JSON object" }, "JWT segment 2 (payload) is not a JSON object"],
  ["-----BEGIN PUBLIC KEY-----\nabc", "pem", { expected: "-----END PUBLIC KEY-----", got: "end of input" }, 'The PEM block has no "-----END PUBLIC KEY-----" line'],
];

for (const [input, kind, fields, message] of ERRORS) {
  test(`error for ${JSON.stringify(input).slice(0, 30)}`, () => {
    const candidate = detect(input, NOW).candidates[0];
    assert.equal(candidate.kind, kind);
    assert.ok(candidate.error, "has an error");
    for (const [key, value] of Object.entries(fields)) assert.equal(candidate.error[key], value, key);
    if (message) assert.equal(candidate.error.message, message);
    else assert.ok(candidate.error.message.length > 0);
  });
}

test("an encoding reading of a secret stays masked (review: alternate rows)", () => {
  // A %-encoded password: the connection row masks it, so the URL-encoded row must too.
  const pctPassword = j("postgres", "://admin:p", "%40ss", "W0rd@db.local:5432/app");
  const plain = j("p", "@ss", "W0rd");
  for (const c of detect(pctPassword, NOW).candidates) {
    if (c.kind === "text") continue;
    assert.ok(c.sensitive, `${c.kind} is sensitive`);
    for (const f of c.fields) {
      if (f.value.includes(plain)) assert.ok(f.sensitive, `${c.kind}.${f.label} is masked`);
    }
  }
  // Base64 of user:pass decodes to a credential: masked.
  const basic = Buffer.from(j("user", ":hun", "ter2")).toString("base64");
  const b64 = detect(basic, NOW).candidates.find((c) => c.kind === "base64");
  assert.ok(b64?.sensitive, "base64 user:pass is sensitive");
  assert.ok(b64.fields.every((f) => f.sensitive), "its decoded field is masked");
  // Ordinary encoded text is not.
  const hello = detect(Buffer.from("hello there, world").toString("base64"), NOW).candidates.find((c) => c.kind === "base64");
  assert.equal(hello?.sensitive, false);
  assert.equal(detect("a%20b%20c", NOW).candidates[0].sensitive, false);
});

test("empty and whitespace input give no candidates", () => {
  assert.deepEqual(detect("", NOW), { candidates: [], truncated: false });
  assert.deepEqual(detect("  \n\t", NOW), { candidates: [], truncated: false });
});

test("reads at most MAX_DETECT_CHARS and says so", () => {
  const big = `{"a": "${"x".repeat(300_000)}"}`;
  const result = detect(big, NOW);
  assert.equal(result.truncated, true);
  assert.equal(MAX_DETECT_CHARS, 200_000);
});

test("hostile inputs finish within the time budget", () => {
  const hostile = [
    "a".repeat(MAX_DETECT_CHARS),
    "=".repeat(MAX_DETECT_CHARS),
    "A=".repeat(MAX_DETECT_CHARS / 2),
    "A=\n".repeat(MAX_DETECT_CHARS / 3),
    "-----BEGIN A-----".repeat(10_000),
    `postgres://${"a:".repeat(2_000)}`,
    `postgres://${"@".repeat(MAX_DETECT_CHARS)}`,
    "%".repeat(MAX_DETECT_CHARS),
    `eyJ${"a.".repeat(MAX_DETECT_CHARS / 2)}`,
    "* ".repeat(MAX_DETECT_CHARS / 2),
    "1".repeat(MAX_DETECT_CHARS),
    "{".repeat(MAX_DETECT_CHARS),
    // URL-encoded, decodes to "a://" plus a run of ':' with no '@': the
    // credential-URL check in decodedLooksSecret once went quadratic on it.
    `a%3A%2F%2F${":".repeat(MAX_DETECT_CHARS - 20)}%20x`,
  ];
  for (const input of hostile) {
    const start = performance.now();
    detect(input, NOW);
    isSensitiveInput(input);
    const ms = performance.now() - start;
    assert.ok(ms < 1500, `${JSON.stringify(input.slice(0, 20))}… took ${ms.toFixed(0)} ms`);
  }
});

test("high-entropy rule: fixed threshold and minimum length", () => {
  assert.equal(HIGH_ENTROPY_MIN_LENGTH, 20);
  assert.equal(HIGH_ENTROPY_MIN_BITS, 3.5);
  assert.equal(isHighEntropyToken("Zq8xP2mL9vR4tY7wK1nB"), true); // 20 random-looking chars
  assert.equal(isHighEntropyToken("Zq8xP2mL9vR4tY7wK1n"), false); // 19: below the minimum
  assert.equal(isHighEntropyToken("aaaaaaaaaaaaaaaaaaaaaaaa"), false); // low entropy
  assert.equal(isHighEntropyToken("two words here for sure ok"), false); // whitespace
  // UUIDs and hex hashes count, by design.
  assert.equal(isHighEntropyToken("550e8400-e29b-41d4-a716-446655440000"), true);
  assert.equal(isHighEntropyToken("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"), true);
  assert.ok(shannonBits("abcd") === 2);
});

test("sensitive inputs are the gated kinds and key-shaped tokens", () => {
  for (const input of [JWT, PEM, j("postgres", "://u:", "p@h/db"), "A_KEY=1\nB_KEY=2", "sk-abcdefghijklmnopqrstuvwx", "Zq8xP2mL9vR4tY7wK1nBqq"]) {
    assert.equal(isSensitiveInput(input), true, input.slice(0, 20));
  }
  for (const input of ["hello world", "*/15 * * * *", '{"a":1}', "1700000000", "forge", "how do I rotate keys"]) {
    assert.equal(isSensitiveInput(input), false, input);
  }
});

test("detect never throws on odd input", () => {
  for (const input of ["\u0000", "\uD800", "%E0%A4%A", "eyJ.eyJ.", "-----BEGIN -----", "@@@", "0x", "::", "a=b=c"]) {
    assert.doesNotThrow(() => detect(input, NOW));
  }
});
