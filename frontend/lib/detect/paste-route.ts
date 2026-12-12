/**
 * Storage routing for a paste into the notes or document editor (M3,
 * docs/designs/forge-front-door.md). Decides whether pasted text goes in as
 * is, is held behind the "Move to vault / Keep as text" chip (one secret,
 * possibly with other text around it), or opens the `.env` review table
 * (a `.env` block, or several secrets in one paste).
 *
 * Deliberately narrower than detect()'s "sensitive": a note full of UUIDs,
 * file paths and ordinary words must paste without a prompt. Only shapes that
 * are credentials on their own count: a JWT, a connection string with a
 * password, a known API key prefix, a private key block, or a mixed
 * letters-and-digits token with high entropy.
 */

import {
  API_KEY_NAMES,
  hasApiKeyPrefix,
  isHighEntropyToken,
  looksLikeJwt,
  parseConnectionString,
  parseEnv,
  parseUuid,
} from "./parsers.ts";

/** Pastes longer than this go in as text, unrouted (matches detect()'s read limit). */
export const MAX_ROUTED_PASTE_CHARS = 200_000;

export interface PastedSecret {
  /** What it looks like: "JWT", "Connection string", "API key", ... */
  label: string;
  /** A name for the vault, prefilled in the chip: "postgres-url", "github-token", ... */
  name: string;
  value: string;
}

/** A row of the `.env` review table, with where its value sits in the pasted text. */
export interface PastedRow {
  key: string;
  value: string;
  /** The value's span in the pasted text (quotes included): its marker goes here. */
  start: number;
  end: number;
}

export type PasteRoute =
  | { kind: "text" }
  | { kind: "secret"; before: string; secret: PastedSecret; after: string }
  | { kind: "env"; rows: PastedRow[] };

const PRIVATE_KEY_RE = /-----BEGIN ((?:[A-Z0-9]+ )*PRIVATE KEY)-----[\s\S]*?-----END \1-----/g;
// Wrapping punctuation that is not part of a token: (key), "key", key.
const LEADING = /^[("'`<[{]+/;
const TRAILING = /[)"'`>\]},.;:!?]+$/;

function classifyToken(token: string): PastedSecret | null {
  if (looksLikeJwt(token)) return { label: "JWT", name: "jwt-token", value: token };
  if (token.includes("://")) {
    const connection = parseConnectionString(token);
    if (connection?.password) {
      const scheme = connection.scheme === "postgresql" ? "postgres" : connection.scheme.replace(/\+.*$/, "");
      return { label: "Connection string", name: `${scheme}-url`, value: token };
    }
    return null;
  }
  if (hasApiKeyPrefix(token)) {
    const name = API_KEY_NAMES.find(([prefix]) => token.startsWith(prefix))?.[1] ?? "api-key";
    return { label: "API key", name, value: token };
  }
  // Paths, ids and plain words are common in notes and are not secrets.
  if (/[/\\]/.test(token) || parseUuid(token)) return null;
  if (!/[0-9]/.test(token) || !/[A-Za-z]/.test(token)) return null;
  if (isHighEntropyToken(token)) return { label: "Secret-looking token", name: "secret", value: token };
  return null;
}

/** A name followed by = or : (not "://"), and an optional opening quote. */
const KEY_ASSIGN = /^[A-Za-z_][A-Za-z0-9_.-]*(?:=|:(?!\/\/))["']?/;

/** db_url or apiKey, not an id like aK3d9fLq2Zx7Vb1N that is half of an "id:secret" credential. */
function looksLikeName(name: string): boolean {
  const digits = name.replace(/[^0-9]/g, "").length;
  if (digits > 3) return false;
  const mixedCase = /[a-z]/.test(name) && /[A-Z]/.test(name);
  return !(mixedCase && digits > 0 && !/[_.-]/.test(name));
}

interface Span {
  start: number;
  end: number;
  secret: PastedSecret;
}

function findSecrets(text: string): Span[] {
  const spans: Span[] = [];
  for (const match of text.matchAll(PRIVATE_KEY_RE)) {
    spans.push({
      start: match.index,
      end: match.index + match[0].length,
      secret: { label: "Private key", name: "private-key", value: match[0] },
    });
  }
  const inKey = (i: number) => spans.some((s) => i >= s.start && i < s.end);
  for (const match of text.matchAll(/\S+/g)) {
    if (inKey(match.index)) continue;
    const raw = match[0];
    const lead = LEADING.exec(raw)?.[0].length ?? 0;
    let token = raw.slice(lead).replace(TRAILING, "");
    if (token.length < 16) continue;
    let start = match.index + lead;
    let secret = classifyToken(token);
    // "token=<key>" or db_url:"<url>": the secret is the value, not the word.
    const assign = KEY_ASSIGN.exec(token);
    if (assign && looksLikeName(assign[0].replace(/[=:"']+$/, "")) && (!secret || secret.label === "Secret-looking token")) {
      const rest = token.slice(assign[0].length).replace(/["']$/, "");
      const inner = rest.length >= 16 ? classifyToken(rest) : null;
      if (inner) {
        secret = inner;
        start += assign[0].length;
        token = rest;
      }
    }
    if (secret) spans.push({ start, end: start + token.length, secret });
  }
  return spans.sort((a, b) => a.start - b.start);
}

// The raw right-hand side of a `.env` line, as parseEnv reads it.
const ENV_ASSIGN_RE = /^([ \t]*(?:export[ \t]+)?[A-Za-z_][A-Za-z0-9_]*[ \t]*=[ \t]*)(.*?)[ \t\r]*$/;

/** Where each pair's value sits in `text`, in parseEnv's order. */
function envValueSpans(text: string): { start: number; end: number }[] {
  const spans: { start: number; end: number }[] = [];
  let offset = 0;
  for (const line of text.split("\n")) {
    const trimmed = line.trim();
    if (trimmed && !trimmed.startsWith("#")) {
      const match = ENV_ASSIGN_RE.exec(line);
      if (match) {
        const start = offset + match[1].length;
        spans.push({ start, end: start + match[2].length });
      }
    }
    offset += line.length + 1;
  }
  return spans;
}

/** Unique names: a second `secret` becomes `secret-2`. */
function uniqueNames(names: string[]): string[] {
  const seen = new Map<string, number>();
  return names.map((name) => {
    const n = (seen.get(name) ?? 0) + 1;
    seen.set(name, n);
    return n === 1 ? name : `${name}-${n}`;
  });
}

export function routePaste(text: string): PasteRoute {
  if (!text.trim() || text.length > MAX_ROUTED_PASTE_CHARS) return { kind: "text" };

  const trimmed = text.trim();
  if (trimmed.includes("=") && !trimmed.includes("-----BEGIN ")) {
    const pairs = parseEnv(trimmed);
    // A single line counts only with an UPPER_CASE key, as in detect().
    if (pairs && (pairs.length > 1 || /^[A-Z][A-Z0-9_]*$/.test(pairs[0][0]))) {
      const spans = envValueSpans(text);
      if (spans.length === pairs.length) {
        return { kind: "env", rows: pairs.map(([key, value], i) => ({ key, value, ...spans[i] })) };
      }
    }
  }

  const spans = findSecrets(text);
  if (spans.length === 0) return { kind: "text" };
  if (spans.length === 1) {
    const [span] = spans;
    return { kind: "secret", before: text.slice(0, span.start), secret: span.secret, after: text.slice(span.end) };
  }
  const keys = uniqueNames(spans.map((s) => s.secret.name));
  return { kind: "env", rows: spans.map((s, i) => ({ key: keys[i], value: s.secret.value, start: s.start, end: s.end })) };
}

/** What replaces a secret in the text once it is in the vault. */
export function vaultMarker(name: string): string {
  return `[secret: ${name}]`;
}

/**
 * The pasted text with each imported row's value replaced by its vault
 * marker, at that row's own place: other text equal to the value (a short
 * value, a repeated one, part of a key) is left alone. Rows the user chose
 * not to import stay as they were.
 */
export function replaceImported(
  text: string,
  rows: { start: number; end: number }[],
  imported: { row: number; name: string }[],
): string {
  const edits = imported
    .filter((i) => rows[i.row])
    .map((i) => ({ ...rows[i.row], name: i.name }))
    .sort((a, b) => b.start - a.start);
  let out = text;
  for (const { start, end, name } of edits) out = out.slice(0, start) + vaultMarker(name) + out.slice(end);
  return out;
}

/** The secret type the vault stores a pasted secret as. */
export function secretTypeFor(label: string): "jwt_secret" | "api_key" | "password" | "ssh_key" | "other" {
  switch (label) {
    case "JWT":
      return "jwt_secret";
    case "API key":
      return "api_key";
    case "Connection string":
      return "password";
    case "Private key":
      return "ssh_key";
    default:
      return "other";
  }
}
