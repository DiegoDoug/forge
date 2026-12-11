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

export type PasteRoute =
  | { kind: "text" }
  | { kind: "secret"; before: string; secret: PastedSecret; after: string }
  | { kind: "env"; rows: { key: string; value: string }[] };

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
    const token = raw.slice(lead).replace(TRAILING, "");
    if (token.length < 16) continue;
    const secret = classifyToken(token);
    if (secret) spans.push({ start: match.index + lead, end: match.index + lead + token.length, secret });
  }
  return spans.sort((a, b) => a.start - b.start);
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
      return { kind: "env", rows: pairs.map(([key, value]) => ({ key, value })) };
    }
  }

  const spans = findSecrets(text);
  if (spans.length === 0) return { kind: "text" };
  if (spans.length === 1) {
    const [span] = spans;
    return { kind: "secret", before: text.slice(0, span.start), secret: span.secret, after: text.slice(span.end) };
  }
  const keys = uniqueNames(spans.map((s) => s.secret.name));
  return { kind: "env", rows: spans.map((s, i) => ({ key: keys[i], value: s.secret.value })) };
}

/** What replaces a secret in the text once it is in the vault. */
export function vaultMarker(name: string): string {
  return `[secret: ${name}]`;
}

/**
 * The pasted text with each imported value replaced by its vault marker.
 * Values the user chose not to import stay as they were.
 */
export function replaceImported(text: string, imported: { value: string; name: string }[]): string {
  // Longest first, so a value that contains another is replaced whole.
  const sorted = [...imported].filter((i) => i.value).sort((a, b) => b.value.length - a.value.length);
  let out = text;
  for (const { value, name } of sorted) out = out.split(value).join(vaultMarker(name));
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
