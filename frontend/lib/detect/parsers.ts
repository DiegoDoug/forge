/**
 * Client-side parsers for the formats Forge recognises in pasted input
 * (docs/designs/forge-front-door.md, M1). Home's inline answers and the tool
 * pages use these same functions, so a pasted value never has to go to the
 * server to be decoded. Every function is pure and has no runtime imports, so
 * `npm test` loads this file directly.
 *
 * Every pattern here is linear: no nested quantifiers, so a hostile 200 KB
 * paste cannot backtrack for long (detect.test.mjs holds a time budget).
 */

/** A recognised format that failed to parse: where, what was expected, what was there. */
export interface ParseError {
  /** 1-based character offset, or the 1-based field number for cron. */
  position: number;
  expected: string;
  got: string;
  /** Ready-to-show sentence built from the three fields above. */
  message: string;
}

export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: ParseError };

function fail(position: number, expected: string, got: string, message: string): { ok: false; error: ParseError } {
  return { ok: false, error: { position, expected, got, message } };
}

function show(text: string, max = 24): string {
  const flat = text.replace(/\s+/g, " ");
  return flat.length > max ? `${flat.slice(0, max)}…` : flat;
}

// --- base64 / base64url / hex / URL encoding ------------------------------------

const BASE64_RE = /^[A-Za-z0-9+/]+={0,2}$/;
const BASE64URL_RE = /^[A-Za-z0-9_-]+$/;

/** Decodes base64 or base64url to bytes; null if it isn't valid. */
export function base64ToBytes(input: string): Uint8Array | null {
  const compact = input.replace(/\s+/g, "");
  if (!compact) return null;
  let normal: string;
  if (BASE64_RE.test(compact)) {
    normal = compact;
  } else if (BASE64URL_RE.test(compact)) {
    normal = compact.replace(/-/g, "+").replace(/_/g, "/");
  } else {
    return null;
  }
  // Unpadded input (base64url, JWT segments) is padded here; padded input
  // must already be a whole number of 4-character groups.
  if (normal.includes("=")) {
    if (normal.length % 4 !== 0) return null;
  } else {
    if (normal.length % 4 === 1) return null;
    normal += "=".repeat((4 - (normal.length % 4)) % 4);
  }
  try {
    const binary = atob(normal);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return bytes;
  } catch {
    return null;
  }
}

/** UTF-8 text if the bytes are valid UTF-8 and mostly printable, else null. */
export function bytesToText(bytes: Uint8Array): string | null {
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return null;
  }
  if (!text) return null;
  let printable = 0;
  for (const ch of text) {
    const code = ch.codePointAt(0) ?? 0;
    if (code === 9 || code === 10 || code === 13 || (code >= 32 && code !== 127)) printable++;
  }
  return printable / [...text].length >= 0.95 ? text : null;
}

export function bytesToHex(bytes: Uint8Array): string {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function encodeBase64(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  for (const b of bytes) binary += String.fromCharCode(b);
  return btoa(binary);
}

export function decodeBase64(input: string): ParseResult<{ text: string | null; hex: string; bytes: number }> {
  const bytes = base64ToBytes(input);
  if (!bytes) {
    const bad = input.replace(/\s+/g, "").search(/[^A-Za-z0-9+/=_-]/);
    if (bad >= 0) {
      return fail(bad + 1, "a base64 character (A–Z, a–z, 0–9, +, /, =)", show(input[bad] ?? ""), `Character ${bad + 1}: "${input[bad]}" is not valid base64`);
    }
    return fail(input.length, "a length that is a multiple of 4", String(input.length), "The base64 length is not a multiple of 4");
  }
  return { ok: true, value: { text: bytesToText(bytes), hex: bytesToHex(bytes), bytes: bytes.length } };
}

const HEX_RE = /^(?:0x)?[0-9a-fA-F]+$/;

export function decodeHex(input: string): ParseResult<{ text: string | null; bytes: number }> {
  const compact = input.trim().replace(/^0x/i, "");
  if (!HEX_RE.test(compact)) {
    const bad = compact.search(/[^0-9a-fA-F]/);
    return fail(bad + 1, "a hex digit (0–9, a–f)", show(compact[bad] ?? ""), `Character ${bad + 1}: "${compact[bad]}" is not a hex digit`);
  }
  if (compact.length % 2 !== 0) {
    return fail(compact.length, "an even number of hex digits", String(compact.length), "Hex needs an even number of digits");
  }
  const bytes = new Uint8Array(compact.length / 2);
  for (let i = 0; i < bytes.length; i++) bytes[i] = parseInt(compact.slice(i * 2, i * 2 + 2), 16);
  return { ok: true, value: { text: bytesToText(bytes), bytes: bytes.length } };
}

export function decodeUrl(input: string): ParseResult<string> {
  try {
    return { ok: true, value: decodeURIComponent(input.replace(/\+/g, " ")) };
  } catch {
    const bad = input.search(/%(?![0-9a-fA-F]{2})/);
    const at = bad >= 0 ? bad : 0;
    return fail(at + 1, "%XX with two hex digits", show(input.slice(at, at + 3)), `Character ${at + 1}: "${input.slice(at, at + 3)}" is not a valid percent escape`);
  }
}

// --- JSON -------------------------------------------------------------------------

/** Position (1-based) from a JSON.parse error message, if the engine gives one. */
function jsonErrorPosition(message: string, input: string): number {
  const pos = /position (\d+)/.exec(message);
  if (pos) return Number(pos[1]) + 1;
  const lineCol = /line (\d+) column (\d+)/.exec(message);
  if (lineCol) {
    const lines = input.split("\n");
    let offset = 0;
    for (let i = 0; i < Number(lineCol[1]) - 1 && i < lines.length; i++) offset += lines[i].length + 1;
    return offset + Number(lineCol[2]);
  }
  return input.length;
}

export function parseJson(input: string): ParseResult<unknown> {
  try {
    return { ok: true, value: JSON.parse(input) };
  } catch (err) {
    const raw = err instanceof Error ? err.message : "";
    const position = Math.min(jsonErrorPosition(raw, input), Math.max(input.length, 1));
    const got = position > input.length ? "end of input" : show(input.slice(position - 1, position + 7), 8);
    const lineNo = input.slice(0, position - 1).split("\n").length;
    return fail(position, "valid JSON", got, `JSON error at line ${lineNo}, character ${position}: unexpected ${got === "end of input" ? got : `"${got}"`}`);
  }
}

// --- JWT --------------------------------------------------------------------------

export interface DecodedJwt {
  header: Record<string, unknown>;
  payload: Record<string, unknown>;
  signature: string;
  /** Seconds since the epoch, when the payload has a numeric `exp`. */
  exp: number | null;
}

const JWT_RE = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*$/;

/** True when the text is shaped like a JWT (three base64url segments, header starts `eyJ`). */
export function looksLikeJwt(input: string): boolean {
  const text = input.trim();
  return text.startsWith("eyJ") && JWT_RE.test(text);
}

function decodeSegment(segment: string, index: number, name: string): ParseResult<Record<string, unknown>> {
  const bytes = base64ToBytes(segment);
  const text = bytes ? bytesToText(bytes) : null;
  if (text === null) {
    return fail(index, `segment ${index} (${name}) as base64url JSON`, show(segment, 12), `JWT segment ${index} (${name}) is not valid base64url`);
  }
  try {
    const value = JSON.parse(text);
    if (value && typeof value === "object" && !Array.isArray(value)) return { ok: true, value };
  } catch {
    // reported below
  }
  return fail(index, `segment ${index} (${name}) as a JSON object`, show(text, 12), `JWT segment ${index} (${name}) is not a JSON object`);
}

/** Decodes a JWT without verifying it. */
export function decodeJwt(input: string): ParseResult<DecodedJwt> {
  // Matches the server (PyJWT): no surrounding whitespace, no "=" padding, base64url only.
  if (input !== input.trim()) {
    return fail(0, "a token without surrounding spaces", "whitespace", "A JWT can't start or end with spaces");
  }
  const parts = input.split(".");
  if (parts.length !== 3) {
    return fail(parts.length, "3 dot-separated segments", String(parts.length), `A JWT has 3 segments; this has ${parts.length}`);
  }
  const names = ["header", "payload", "signature"];
  for (let i = 0; i < 3; i++) {
    if (!/^[A-Za-z0-9_-]*$/.test(parts[i])) {
      const n = i + 1;
      return fail(n, `segment ${n} (${names[i]}) in base64url without padding`, show(parts[i], 12), `JWT segment ${n} (${names[i]}) is not valid base64url`);
    }
  }
  const header = decodeSegment(parts[0], 1, "header");
  if (!header.ok) return header;
  const payload = decodeSegment(parts[1], 2, "payload");
  if (!payload.ok) return payload;
  const exp = typeof payload.value.exp === "number" ? payload.value.exp : null;
  return { ok: true, value: { header: header.value, payload: payload.value, signature: parts[2], exp } };
}

// --- UUID -------------------------------------------------------------------------

const UUID_RE = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;

export function parseUuid(input: string): { version: number; variant: string } | null {
  const text = input.trim();
  if (!UUID_RE.test(text)) return null;
  const version = parseInt(text[14], 16);
  const v = parseInt(text[19], 16);
  const variant = v < 8 ? "NCS" : v < 12 ? "RFC 4122" : v < 14 ? "Microsoft" : "future";
  return { version, variant };
}

// --- timestamps -------------------------------------------------------------------

export interface ParsedTimestamp {
  date: Date;
  unit: "seconds" | "milliseconds" | "iso";
}

const ISO_RE = /^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}:?\d{2})?)?$/;
// 2001-09-09 to 2100-01-01: a bare 9-10 digit integer in this range reads as Unix seconds.
const MIN_SECONDS = 1_000_000_000;
const MAX_SECONDS = 4_102_444_800;

export function parseTimestamp(input: string): ParsedTimestamp | null {
  const text = input.trim();
  if (/^\d{9,10}$/.test(text)) {
    const n = Number(text);
    if (n >= MIN_SECONDS && n < MAX_SECONDS) return { date: new Date(n * 1000), unit: "seconds" };
    return null;
  }
  if (/^\d{12,13}$/.test(text)) {
    const n = Number(text);
    if (n >= MIN_SECONDS * 1000 && n < MAX_SECONDS * 1000) return { date: new Date(n), unit: "milliseconds" };
    return null;
  }
  if (ISO_RE.test(text)) {
    const date = new Date(text.replace(" ", "T"));
    if (!Number.isNaN(date.getTime())) return { date, unit: "iso" };
  }
  return null;
}

/** "in 2 days", "3 hours ago" relative to `now`. */
export function relativeTime(target: Date, now: Date = new Date()): string {
  const diff = target.getTime() - now.getTime();
  const abs = Math.abs(diff);
  const units: [number, string][] = [
    [365 * 86_400_000, "year"],
    [30 * 86_400_000, "month"],
    [86_400_000, "day"],
    [3_600_000, "hour"],
    [60_000, "minute"],
  ];
  for (const [ms, name] of units) {
    if (abs >= ms) {
      const n = Math.floor(abs / ms);
      const label = `${n} ${name}${n === 1 ? "" : "s"}`;
      return diff >= 0 ? `in ${label}` : `${label} ago`;
    }
  }
  return diff >= 0 ? "in under a minute" : "under a minute ago";
}

// --- PEM --------------------------------------------------------------------------

export interface ParsedPem {
  label: string;
  isPrivate: boolean;
  body: string;
  bytes: number;
}

const PEM_BEGIN_RE = /-----BEGIN ([A-Z0-9 ]{1,40})-----/;

export function parsePem(input: string): ParseResult<ParsedPem> | null {
  const begin = PEM_BEGIN_RE.exec(input);
  if (!begin) return null;
  const label = begin[1];
  const endMarker = `-----END ${label}-----`;
  const start = begin.index + begin[0].length;
  const end = input.indexOf(endMarker, start);
  if (end < 0) {
    return fail(input.length, endMarker, "end of input", `The PEM block has no "${endMarker}" line`);
  }
  const body = input.slice(start, end).replace(/\s+/g, "");
  const bytes = base64ToBytes(body);
  if (!bytes && !/ENCRYPTED/.test(input.slice(start, end))) {
    return fail(start + 1, "base64 between the BEGIN and END lines", show(body, 12), "The PEM body is not valid base64");
  }
  return { ok: true, value: { label, isPrivate: /PRIVATE KEY/.test(label), body, bytes: bytes?.length ?? 0 } };
}

// --- connection strings -----------------------------------------------------------

export interface ParsedConnection {
  scheme: string;
  user: string | null;
  password: string | null;
  host: string;
  port: string | null;
  database: string | null;
  params: [string, string][];
}

const CONNECTION_SCHEMES = [
  "postgres",
  "postgresql",
  "mysql",
  "mariadb",
  "mongodb",
  "mongodb+srv",
  "redis",
  "rediss",
  "amqp",
  "amqps",
  "mssql",
  "sqlserver",
  "clickhouse",
  "cockroachdb",
  "sqlite",
];
const CONNECTION_RE = /^([a-z][a-z0-9+]*):\/\/(?:([^:@/\s]*)(?::([^@/\s]*))?@)?([^:/?\s]*)(?::(\d{1,5}))?(?:\/([^?\s]*))?(?:\?(\S*))?$/;

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

export function parseConnectionString(input: string): ParsedConnection | null {
  const match = CONNECTION_RE.exec(input.trim());
  if (!match) return null;
  const scheme = match[1].toLowerCase();
  if (!CONNECTION_SCHEMES.includes(scheme)) return null;
  const params: [string, string][] = [];
  for (const pair of (match[7] ?? "").split("&")) {
    if (!pair) continue;
    const eq = pair.indexOf("=");
    params.push(eq < 0 ? [safeDecode(pair), ""] : [safeDecode(pair.slice(0, eq)), safeDecode(pair.slice(eq + 1))]);
  }
  return {
    scheme,
    user: match[2] ? safeDecode(match[2]) : null,
    password: match[3] !== undefined ? safeDecode(match[3]) : null,
    host: match[4],
    port: match[5] ?? null,
    database: match[6] ? safeDecode(match[6]) : null,
    params,
  };
}

// --- .env blocks ------------------------------------------------------------------

const ENV_LINE_RE = /^(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=(.*)$/;

/** KEY=value pairs if every non-blank, non-comment line is an assignment. */
export function parseEnv(input: string): [string, string][] | null {
  const pairs: [string, string][] = [];
  for (const raw of input.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const match = ENV_LINE_RE.exec(line);
    if (!match) return null;
    let value = match[2].trim();
    if (value.length >= 2 && (value[0] === '"' || value[0] === "'") && value.endsWith(value[0])) value = value.slice(1, -1);
    pairs.push([match[1], value]);
  }
  return pairs.length ? pairs : null;
}

// --- cron -------------------------------------------------------------------------

interface CronField {
  name: string;
  min: number;
  max: number;
  names?: string[];
}

const CRON_FIELDS: CronField[] = [
  { name: "minute", min: 0, max: 59 },
  { name: "hour", min: 0, max: 23 },
  { name: "day of month", min: 1, max: 31 },
  { name: "month", min: 1, max: 12, names: ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"] },
  { name: "day of week", min: 0, max: 7, names: ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"] },
];

/** The optional sixth field, as the server's croniter reads it: seconds, last. */
const CRON_SECONDS: CronField = { name: "second", min: 0, max: 59 };
const DAYS_IN_MONTH = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

const CRON_TOKEN_RE = /^[0-9A-Za-z*?/,-]+$/;
const CRON_MACROS: Record<string, string> = {
  "@yearly": "0 0 1 1 *",
  "@annually": "0 0 1 1 *",
  "@monthly": "0 0 1 * *",
  "@weekly": "0 0 * * 0",
  "@daily": "0 0 * * *",
  "@midnight": "0 0 * * *",
  "@hourly": "0 * * * *",
};

/** True when the text has the shape of a 5- or 6-field cron expression (or a macro). */
export function looksLikeCron(input: string): boolean {
  const text = input.trim();
  if (text.toLowerCase() in CRON_MACROS) return true;
  const fields = text.split(/\s+/);
  if ((fields.length !== 5 && fields.length !== 6) || !fields.every((f) => CRON_TOKEN_RE.test(f))) return false;
  // At least one cron operator, or all-numeric fields; plain words are not cron.
  return fields.some((f) => /[*/,-]/.test(f)) || fields.every((f) => /^\d+$/.test(f));
}

function fieldValue(token: string, field: CronField): number | null {
  if (/^\d+$/.test(token)) return Number(token);
  const index = field.names?.indexOf(token.toUpperCase()) ?? -1;
  return index >= 0 ? index + (field.min === 1 ? 1 : 0) : null;
}

function rangeText(field: CronField): string {
  return `${field.min}–${field.max}`;
}

function checkCronField(token: string, field: CronField, index: number): ParseError | null {
  const bad = (got: string) => ({
    position: index + 1,
    expected: rangeText(field),
    got,
    message: `cron field ${index + 1} (${field.name}): ${got} is outside ${rangeText(field)}`,
  });
  for (const part of token.split(",")) {
    const [base, step] = part.split("/");
    if (step !== undefined && !/^\d+$/.test(step)) {
      return { position: index + 1, expected: "a number after /", got: step || "nothing", message: `cron field ${index + 1} (${field.name}): step "${step}" is not a number` };
    }
    if (step !== undefined && Number(step) === 0) {
      return { position: index + 1, expected: "a step of 1 or more", got: "0", message: `cron field ${index + 1} (${field.name}): a step of 0 never runs` };
    }
    if (base === "*" || base === "?") continue;
    // "L": the last day of the month (day of month only, as croniter reads it).
    if (base === "L" && field.name === "day of month" && step === undefined) continue;
    const ends = base.split("-");
    if (ends.length > 2 || ends.some((e) => e === "")) {
      return { position: index + 1, expected: `a value or range in ${rangeText(field)}`, got: base, message: `cron field ${index + 1} (${field.name}): "${base}" is not a value or range` };
    }
    const values = ends.map((e) => fieldValue(e, field));
    for (let i = 0; i < values.length; i++) {
      const value = values[i];
      if (value === null) {
        return { position: index + 1, expected: `a value in ${rangeText(field)}`, got: ends[i], message: `cron field ${index + 1} (${field.name}): "${ends[i]}" is not a value` };
      }
      if (value < field.min || value > field.max) return bad(String(value));
    }
    if (values.length === 2 && (values[0] as number) > (values[1] as number)) {
      return { position: index + 1, expected: "a range that goes up", got: base, message: `cron field ${index + 1} (${field.name}): range ${base} goes backwards` };
    }
  }
  return null;
}

/** Every value a valid field token selects (L counts as day 28, which every month has). */
function expandCronField(token: string, field: CronField): Set<number> {
  const out = new Set<number>();
  for (const part of token.split(",")) {
    const [base, stepText] = part.split("/");
    const step = stepText === undefined ? 1 : Number(stepText);
    let lo = field.min;
    let hi = field.max;
    if (base === "L") {
      lo = hi = 28;
    } else if (base !== "*" && base !== "?") {
      const ends = base.split("-").map((e) => fieldValue(e, field) as number);
      lo = ends[0];
      hi = ends.length === 2 ? ends[1] : stepText === undefined ? ends[0] : field.max;
    }
    for (let v = lo; v <= hi; v += step) out.add(v);
  }
  return out;
}

/** A day of month that none of the chosen months has (31 February): croniter never finds a run. */
function impossibleDate(dom: string, month: string): ParseError | null {
  if (dom === "*" || dom === "?") return null;
  const days = expandCronField(dom, CRON_FIELDS[2]);
  const months = expandCronField(month, CRON_FIELDS[3]);
  for (const m of months) {
    for (const d of days) if (d <= DAYS_IN_MONTH[m - 1]) return null;
  }
  const monthText = [...months].map((m) => MONTH_NAMES[m]).join(", ");
  return {
    position: 3,
    expected: "a day the chosen months have",
    got: dom,
    message: `cron field 3 (day of month): day ${dom} never comes in ${monthText}`,
  };
}

const DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const MONTH_NAMES = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

function describeList(token: string, field: CronField, unit: string): string | null {
  if (token === "*" || token === "?") return null;
  const step = /^\*\/(\d+)$/.exec(token);
  if (step) return `every ${step[1]} ${unit}s`;
  const label = (value: string) => {
    const n = fieldValue(value, field);
    if (n === null) return value;
    if (field.name === "day of week") return DAY_NAMES[n];
    if (field.name === "month") return MONTH_NAMES[n];
    return String(n);
  };
  const parts = token.split(",").map((part) => {
    const [base, s] = part.split("/");
    const range = base.split("-").map(label).join(" through ");
    return s ? `${range}, every ${s} ${unit}s` : range;
  });
  return parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}` : parts[0];
}

function pad(n: string): string {
  return n.padStart(2, "0");
}

/** Plain-language description of a valid 5- or 6-field expression. */
function describeCron(fields: string[]): string {
  const [minute, hour, dom, month, dow, second] = fields;
  let time: string;
  if (/^\d+$/.test(minute) && /^\d+$/.test(hour)) {
    time = `At ${pad(hour)}:${pad(minute)}`;
  } else if (minute === "*" && hour === "*") {
    time = "Every minute";
  } else {
    const m = minute === "*" ? "every minute" : /^\*\/\d+$/.test(minute) ? describeList(minute, CRON_FIELDS[0], "minute") : `at minute ${describeList(minute, CRON_FIELDS[0], "minute")}`;
    const h = hour === "*" ? "" : /^\*\/\d+$/.test(hour) ? `, ${describeList(hour, CRON_FIELDS[1], "hour")}` : `, during hour ${describeList(hour, CRON_FIELDS[1], "hour")}`;
    time = `${m ? m[0].toUpperCase() + m.slice(1) : ""}${h}`;
  }
  const extra: string[] = [];
  if (second !== undefined && second !== "0") {
    const sec = describeList(second, CRON_SECONDS, "second");
    extra.push(sec === null ? "every second" : /^every/.test(sec) ? sec : `at second ${sec}`);
  }
  const d = dom === "L" ? "the last day of the month" : describeList(dom, CRON_FIELDS[2], "day");
  if (d) extra.push(/^every/.test(d) || dom === "L" ? (dom === "L" ? `on ${d}` : d) : `on day ${d} of the month`);
  const w = describeList(dow, CRON_FIELDS[4], "day");
  if (w) extra.push(/^every/.test(w) ? w : `on ${w}`);
  const mo = describeList(month, CRON_FIELDS[3], "month");
  if (mo) extra.push(/^every/.test(mo) ? mo : `in ${mo}`);
  return [time, ...extra].join(", ");
}

export interface ParsedCron {
  fields: string[];
  description: string;
}

export function parseCron(input: string): ParseResult<ParsedCron> {
  let text = input.trim();
  const macro = CRON_MACROS[text.toLowerCase()];
  if (macro) text = macro;
  const fields = text.split(/\s+/);
  if (fields.length !== 5 && fields.length !== 6) {
    return fail(fields.length, "5 fields (minute hour day-of-month month day-of-week), or 6 with seconds last", String(fields.length), `A cron expression has 5 fields (6 with seconds); this has ${fields.length}`);
  }
  const specs = [...CRON_FIELDS, CRON_SECONDS];
  for (let i = 0; i < fields.length; i++) {
    if (!CRON_TOKEN_RE.test(fields[i])) {
      return fail(i + 1, `a value in ${rangeText(specs[i])}`, fields[i], `cron field ${i + 1} (${specs[i].name}): "${fields[i]}" is not valid`);
    }
    const error = checkCronField(fields[i], specs[i], i);
    if (error) return { ok: false, error };
  }
  const impossible = impossibleDate(fields[2], fields[3]);
  if (impossible) return { ok: false, error: impossible };
  return { ok: true, value: { fields, description: describeCron(fields) } };
}

// --- high-entropy tokens ----------------------------------------------------------

/** Minimum length and bits per character for a whitespace-free token to count as a secret. */
export const HIGH_ENTROPY_MIN_LENGTH = 20;
export const HIGH_ENTROPY_MIN_BITS = 3.5;
const API_KEY_PREFIX_RE = /^(?:sk-|sk_live_|sk_test_|rk_live_|pk_live_|ghp_|gho_|ghu_|ghs_|ghr_|github_pat_|glpat-|xox[abpr]-|AKIA|ASIA|AIza|SG\.|npm_|pypi-|hf_)/;

export function shannonBits(text: string): number {
  const counts = new Map<string, number>();
  for (const ch of text) counts.set(ch, (counts.get(ch) ?? 0) + 1);
  const length = [...text].length;
  let bits = 0;
  for (const n of counts.values()) {
    const p = n / length;
    bits -= p * Math.log2(p);
  }
  return bits;
}

/**
 * True for an API-key-shaped or high-entropy token: no whitespace, at least
 * HIGH_ENTROPY_MIN_LENGTH characters, and either a known key prefix or at
 * least HIGH_ENTROPY_MIN_BITS bits per character. UUIDs and hex hashes count,
 * by design: they are often credentials.
 */
/** A vault name for each API key prefix, most specific first (sk_live_ before sk-). */
export const API_KEY_NAMES: [string, string][] = [
  ["sk_live_", "stripe-key"],
  ["sk_test_", "stripe-key"],
  ["rk_live_", "stripe-key"],
  ["pk_live_", "stripe-key"],
  ["github_pat_", "github-token"],
  ["ghp_", "github-token"],
  ["gho_", "github-token"],
  ["ghu_", "github-token"],
  ["ghs_", "github-token"],
  ["ghr_", "github-token"],
  ["glpat-", "gitlab-token"],
  ["xox", "slack-token"],
  ["AKIA", "aws-access-key"],
  ["ASIA", "aws-access-key"],
  ["AIza", "google-api-key"],
  ["SG.", "sendgrid-key"],
  ["npm_", "npm-token"],
  ["pypi-", "pypi-token"],
  ["hf_", "huggingface-token"],
  ["sk-", "api-key"],
];

/** True for a token that starts with a well-known API key prefix (sk-, ghp_, AKIA, ...). */
export function hasApiKeyPrefix(input: string): boolean {
  const text = input.trim();
  return text.length >= 16 && !/\s/.test(text) && API_KEY_PREFIX_RE.test(text);
}

export function isHighEntropyToken(input: string): boolean {
  const text = input.trim();
  if (!text || /\s/.test(text)) return false;
  if (hasApiKeyPrefix(text)) return true;
  // UUIDs fall just under the threshold (~3.4 bits) but are often used as
  // credentials, so they count by rule.
  if (UUID_RE.test(text)) return true;
  if (text.length < HIGH_ENTROPY_MIN_LENGTH) return false;
  return shannonBits(text) >= HIGH_ENTROPY_MIN_BITS;
}
