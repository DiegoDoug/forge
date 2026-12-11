/**
 * detect(): what is this pasted text? (docs/designs/forge-front-door.md, M1)
 *
 * Returns ranked candidates, most specific first:
 * 1. strict formats with a validator, in this order: JWT, PEM, cron, UUID,
 *    connection string, `.env` block, Unix/ISO timestamp, JSON (a bare
 *    integer ranks as a Unix timestamp before a JSON number);
 * 2. generic encodings: base64, hex, URL-encoded text;
 * 3. plain text.
 * Each candidate carries its answer as labelled fields, computed here in the
 * browser; pasted input is never sent anywhere to be decoded.
 *
 * Pure, no React and no network, and imports only ./parsers.ts, so the
 * fixture tests (detect.test.mjs) run it directly.
 */

import {
  type ParseError,
  decodeBase64,
  decodeHex,
  decodeJwt,
  decodeUrl,
  hasApiKeyPrefix,
  isHighEntropyToken,
  looksLikeCron,
  looksLikeJwt,
  parseConnectionString,
  parseCron,
  parseEnv,
  parseJson,
  parsePem,
  parseTimestamp,
  parseUuid,
  relativeTime,
} from "./parsers.ts";

/** detect() reads at most this many characters of its input. */
export const MAX_DETECT_CHARS = 200_000;
/** Connection strings longer than this are not tried (keeps the regex cheap). */
const MAX_CONNECTION_CHARS = 4_096;

export type DetectKind =
  | "jwt"
  | "pem"
  | "cron"
  | "uuid"
  | "connection"
  | "env"
  | "timestamp"
  | "json"
  | "base64"
  | "hex"
  | "url-encoded"
  | "text";

export type DetectTier = "strict" | "encoding" | "text";

export interface AnswerField {
  label: string;
  value: string;
  /** Rendered masked, with a per-field Reveal; never in the DOM until revealed. */
  sensitive?: boolean;
  /** Multi-line value shown as a block, not a one-line row. */
  block?: boolean;
}

export interface Candidate {
  kind: DetectKind;
  tier: DetectTier;
  /** "JWT", "Cron expression", ... */
  label: string;
  /** One fact for the header row: "HS256 · expires in 2 days". */
  fact?: string;
  /** A one-line preview for a collapsed alternate row. */
  preview: string;
  fields: AnswerField[];
  /** Set when the input is recognisably this kind but does not parse. */
  error?: ParseError;
  /** True when the input itself should be treated as a secret. */
  sensitive: boolean;
}

export interface DetectResult {
  candidates: Candidate[];
  /** The input was longer than MAX_DETECT_CHARS and only its start was read. */
  truncated: boolean;
}

function oneLine(text: string, max = 60): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > max ? `${flat.slice(0, max)}…` : flat;
}

function pretty(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function jwtCandidate(text: string, now: Date): Candidate {
  const decoded = decodeJwt(text);
  if (!decoded.ok) {
    return { kind: "jwt", tier: "strict", label: "JWT", preview: decoded.error.message, fields: [], error: decoded.error, sensitive: true };
  }
  const { header, payload, signature, exp } = decoded.value;
  const facts: string[] = [];
  if (typeof header.alg === "string") facts.push(header.alg);
  if (exp !== null) {
    const when = new Date(exp * 1000);
    facts.push(when.getTime() < now.getTime() ? `expired ${relativeTime(when, now)}` : `expires ${relativeTime(when, now)}`);
  }
  const fields: AnswerField[] = [
    { label: "Header", value: pretty(header), block: true },
    { label: "Payload", value: pretty(payload), block: true },
  ];
  if (signature) fields.push({ label: "Signature", value: signature, sensitive: true });
  return {
    kind: "jwt",
    tier: "strict",
    label: "JWT",
    fact: facts.join(" · ") || undefined,
    preview: `${facts.join(" · ") || "JSON Web Token"}${typeof payload.sub === "string" ? ` · sub ${payload.sub}` : ""}`,
    fields,
    sensitive: true,
  };
}

function pemCandidate(text: string): Candidate | null {
  const parsed = parsePem(text);
  if (!parsed) return null;
  if (!parsed.ok) {
    return { kind: "pem", tier: "strict", label: "PEM block", preview: parsed.error.message, fields: [], error: parsed.error, sensitive: true };
  }
  const { label, body, bytes } = parsed.value;
  return {
    kind: "pem",
    tier: "strict",
    label: "PEM block",
    fact: label.toLowerCase(),
    preview: `${label.toLowerCase()}${bytes ? ` · ${bytes} bytes` : ""}`,
    fields: [
      { label: "Type", value: label },
      ...(bytes ? [{ label: "Size", value: `${bytes} bytes` }] : []),
      { label: "Body", value: body, sensitive: true, block: true },
    ],
    // Certificates too: the gate treats every PEM block as sensitive.
    sensitive: true,
  };
}

function cronCandidate(text: string): Candidate {
  const parsed = parseCron(text);
  if (!parsed.ok) {
    return { kind: "cron", tier: "strict", label: "Cron expression", preview: parsed.error.message, fields: [], error: parsed.error, sensitive: false };
  }
  const names = ["Minute", "Hour", "Day of month", "Month", "Day of week"];
  return {
    kind: "cron",
    tier: "strict",
    label: "Cron expression",
    fact: parsed.value.description,
    preview: parsed.value.description,
    fields: [
      { label: "Meaning", value: parsed.value.description },
      ...parsed.value.fields.map((value, i) => ({ label: names[i], value })),
    ],
    sensitive: false,
  };
}

function connectionCandidate(text: string): Candidate | null {
  if (text.length > MAX_CONNECTION_CHARS) return null;
  const parsed = parseConnectionString(text);
  if (!parsed) return null;
  const fields: AnswerField[] = [{ label: "Scheme", value: parsed.scheme }];
  if (parsed.user) fields.push({ label: "User", value: parsed.user });
  if (parsed.password !== null) fields.push({ label: "Password", value: parsed.password, sensitive: true });
  fields.push({ label: "Host", value: parsed.host || "(none)" });
  if (parsed.port) fields.push({ label: "Port", value: parsed.port });
  if (parsed.database) fields.push({ label: "Database", value: parsed.database });
  for (const [key, value] of parsed.params) {
    const secretParam = /pass|secret|token|key/i.test(key);
    fields.push({ label: key, value, sensitive: secretParam || undefined });
  }
  const where = `${parsed.host}${parsed.port ? `:${parsed.port}` : ""}`;
  return {
    kind: "connection",
    tier: "strict",
    label: "Connection string",
    fact: `${parsed.scheme} · ${where}`,
    preview: `${parsed.scheme} · ${where}${parsed.database ? `/${parsed.database}` : ""}`,
    fields,
    sensitive: true,
  };
}

function envCandidate(text: string): Candidate | null {
  if (!text.includes("=")) return null;
  const pairs = parseEnv(text);
  if (!pairs) return null;
  // One bare `a=b` line is too weak; a single line needs an uppercase key.
  if (pairs.length === 1 && !/^[A-Z][A-Z0-9_]*$/.test(pairs[0][0])) return null;
  return {
    kind: "env",
    tier: "strict",
    label: ".env block",
    fact: `${pairs.length} variable${pairs.length === 1 ? "" : "s"}`,
    preview: pairs.map(([key]) => key).join(", "),
    fields: pairs.map(([key, value]) => ({ label: key, value, sensitive: true })),
    sensitive: true,
  };
}

function timestampCandidate(text: string, now: Date): Candidate | null {
  const parsed = parseTimestamp(text);
  if (!parsed) return null;
  const iso = parsed.date.toISOString();
  const unitLabel = parsed.unit === "iso" ? "ISO 8601" : `Unix ${parsed.unit}`;
  return {
    kind: "timestamp",
    tier: "strict",
    label: "Timestamp",
    fact: `${unitLabel} · ${relativeTime(parsed.date, now)}`,
    preview: `${iso} · ${relativeTime(parsed.date, now)}`,
    fields: [
      { label: "UTC", value: iso },
      { label: "Local", value: parsed.date.toString() },
      { label: "Unix seconds", value: String(Math.floor(parsed.date.getTime() / 1000)) },
      { label: "Unix milliseconds", value: String(parsed.date.getTime()) },
      { label: "Relative", value: relativeTime(parsed.date, now) },
    ],
    sensitive: false,
  };
}

function jsonCandidate(text: string): Candidate | null {
  const first = text[0];
  const bareNumber = /^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(text);
  if (first !== "{" && first !== "[" && !bareNumber) return null;
  const parsed = parseJson(text);
  if (!parsed.ok) {
    return { kind: "json", tier: "strict", label: "JSON", preview: parsed.error.message, fields: [], error: parsed.error, sensitive: false };
  }
  const value = parsed.value;
  const shape = Array.isArray(value)
    ? `array of ${value.length}`
    : value !== null && typeof value === "object"
      ? `object with ${Object.keys(value).length} key${Object.keys(value).length === 1 ? "" : "s"}`
      : typeof value;
  return {
    kind: "json",
    tier: "strict",
    label: "JSON",
    fact: shape,
    preview: shape,
    fields: [{ label: "Formatted", value: pretty(value), block: true }],
    sensitive: false,
  };
}

function base64Candidate(text: string): Candidate | null {
  if (text.length < 8 || /\s/.test(text.trim())) return null;
  if (!/^[A-Za-z0-9+/_-]+={0,2}$/.test(text)) return null;
  const decoded = decodeBase64(text);
  if (!decoded.ok) return null;
  const { text: decodedText, hex, bytes } = decoded.value;
  // An even-length run of hex digits is read as hex, not base64.
  if (/^(?:0x)?[0-9a-fA-F]+$/i.test(text) && text.replace(/^0x/i, "").length % 2 === 0) return null;
  if (decodedText === null && bytes < 8) return null;
  return {
    kind: "base64",
    tier: "encoding",
    label: "Base64",
    fact: `${bytes} bytes${decodedText === null ? " · binary" : ""}`,
    preview: decodedText !== null ? oneLine(decodedText) : `${bytes} bytes of binary`,
    fields: decodedText !== null ? [{ label: "Decoded", value: decodedText, block: decodedText.includes("\n") }] : [{ label: "Hex", value: hex, block: true }],
    // Base64 of random bytes is usually key material.
    sensitive: decodedText === null,
  };
}

function hexCandidate(text: string): Candidate | null {
  const compact = text.replace(/^0x/i, "");
  // All-decimal digits read as a number, not hex.
  if (/^\d+$/.test(text)) return null;
  if (compact.length < 8 || compact.length % 2 !== 0 || !/^[0-9a-fA-F]+$/.test(compact)) return null;
  const decoded = decodeHex(text);
  if (!decoded.ok) return null;
  const fields: AnswerField[] = [{ label: "Bytes", value: String(decoded.value.bytes) }];
  if (decoded.value.text !== null) fields.push({ label: "As text", value: decoded.value.text });
  if (compact.length <= 16) fields.push({ label: "As integer", value: BigInt(`0x${compact}`).toString() });
  const hashName = ({ 32: "MD5", 40: "SHA-1", 64: "SHA-256", 128: "SHA-512" } as Record<number, string>)[compact.length];
  return {
    kind: "hex",
    tier: "encoding",
    label: "Hex",
    fact: hashName ? `${decoded.value.bytes} bytes · ${hashName}-sized` : `${decoded.value.bytes} bytes`,
    preview: decoded.value.text !== null ? oneLine(decoded.value.text) : `${decoded.value.bytes} bytes`,
    fields,
    sensitive: false,
  };
}

function urlCandidate(text: string): Candidate | null {
  if (!/%[0-9a-fA-F]{2}/.test(text)) return null;
  const decoded = decodeUrl(text);
  if (!decoded.ok) {
    return { kind: "url-encoded", tier: "encoding", label: "URL-encoded text", preview: decoded.error.message, fields: [], error: decoded.error, sensitive: false };
  }
  if (decoded.value === text) return null;
  return {
    kind: "url-encoded",
    tier: "encoding",
    label: "URL-encoded text",
    preview: oneLine(decoded.value),
    fields: [{ label: "Decoded", value: decoded.value, block: decoded.value.includes("\n") }],
    sensitive: false,
  };
}

function textCandidate(text: string, sensitive: boolean): Candidate {
  const lines = text.split("\n").length;
  const bytes = new TextEncoder().encode(text).length;
  const chars = [...text].length;
  return {
    kind: "text",
    tier: "text",
    label: sensitive ? "Secret-looking token" : "Plain text",
    fact: `${chars} character${chars === 1 ? "" : "s"}`,
    preview: `${chars} characters · ${lines} line${lines === 1 ? "" : "s"}`,
    fields: [
      { label: "Characters", value: String(chars) },
      { label: "Lines", value: String(lines) },
      { label: "Bytes (UTF-8)", value: String(bytes) },
    ],
    sensitive,
  };
}

/** `user:pass`, a URL with credentials, or text whose own strict reading is sensitive. */
function decodedLooksSecret(value: string): boolean {
  const text = value.trim();
  if (!text) return false;
  if (/^[^\s:@/]{1,128}:\S+$/.test(text) && !/^\d{1,2}:\d{2}/.test(text)) return true;
  // The user part excludes ':' so a long ':' run without '@' stays linear.
  if (/^[a-z][a-z0-9+.-]*:\/\/[^\s/@:]+:[^\s/@]*@/i.test(text)) return true;
  if (text.includes("-----BEGIN ") || isHighEntropyToken(text)) return true;
  return envCandidate(text)?.sensitive === true;
}

function maskCandidate(c: Candidate): void {
  c.sensitive = true;
  c.fields = c.fields.map((f) => ({ ...f, sensitive: true }));
}

/** Ranked candidates for `input`. Never throws for any string. */
export function detect(input: string, now: Date = new Date()): DetectResult {
  const truncated = input.length > MAX_DETECT_CHARS;
  const raw = truncated ? input.slice(0, MAX_DETECT_CHARS) : input;
  const text = raw.trim();
  if (!text) return { candidates: [], truncated: false };

  const strict: Candidate[] = [];
  const singleToken = !/\s/.test(text);

  if (singleToken && looksLikeJwt(text)) strict.push(jwtCandidate(text, now));
  if (text.includes("-----BEGIN ")) {
    const pem = pemCandidate(text);
    if (pem) strict.push(pem);
  }
  if (!text.includes("\n") && looksLikeCron(text)) strict.push(cronCandidate(text));
  if (singleToken && parseUuid(text)) {
    const uuid = parseUuid(text)!;
    strict.push({
      kind: "uuid",
      tier: "strict",
      label: "UUID",
      fact: `version ${uuid.version} · ${uuid.variant}`,
      preview: `version ${uuid.version} · ${uuid.variant}`,
      fields: [
        { label: "Version", value: String(uuid.version) },
        { label: "Variant", value: uuid.variant },
        { label: "Lowercase", value: text.toLowerCase() },
      ],
      sensitive: false,
    });
  }
  if (singleToken && text.includes("://")) {
    const connection = connectionCandidate(text);
    if (connection) strict.push(connection);
  }
  if (!strict.some((c) => c.kind === "pem")) {
    const env = envCandidate(text);
    if (env) strict.push(env);
  }
  // A bare integer ranks as a Unix timestamp before a JSON number.
  if (singleToken) {
    const timestamp = timestampCandidate(text, now);
    if (timestamp) strict.push(timestamp);
  }
  const json = jsonCandidate(text);
  if (json) strict.push(json);

  const encodings: Candidate[] = [];
  if (singleToken && !hasApiKeyPrefix(text) && !strict.some((c) => c.kind === "jwt" || c.kind === "uuid")) {
    const base64 = base64Candidate(text);
    if (base64) encodings.push(base64);
    const hex = hexCandidate(text);
    if (hex) encodings.push(hex);
  }
  const url = urlCandidate(text);
  if (url) encodings.push(url);

  // An encoding reading of a secret is the same secret: when a strict reading
  // is sensitive (a connection string whose password is %-encoded), or the
  // decoded text is itself credential-shaped, the encoding row is masked too.
  const inputSensitive = strict.some((c) => c.sensitive);
  for (const c of encodings) {
    if (inputSensitive || c.sensitive || c.fields.some((f) => decodedLooksSecret(f.value))) maskCandidate(c);
  }

  const ranked = [...strict, ...encodings];
  const sensitive = ranked.some((c) => c.sensitive) || isHighEntropyToken(text);
  ranked.push(textCandidate(text, sensitive && ranked.length === 0));
  return { candidates: ranked, truncated };
}

/**
 * True when the input must stay out of server search: a sensitive kind (JWT,
 * PEM, connection string, `.env`) or an API-key-shaped / high-entropy token.
 */
export function isSensitiveInput(input: string): boolean {
  const text = input.length > MAX_DETECT_CHARS ? input.slice(0, MAX_DETECT_CHARS) : input;
  if (isHighEntropyToken(text)) return true;
  return detect(text).candidates.some((c) => c.sensitive);
}
