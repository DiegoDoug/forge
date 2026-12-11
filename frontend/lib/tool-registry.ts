/**
 * The one tool registry (docs/designs/forge-front-door.md, M1). It feeds the
 * Tools page, the command palette (every tool indexed by name), `detect()`
 * routing on Home, and Workbench pins.
 *
 * Tool IDs live in `tool-ids.json` (kind `tool` only). The backend keeps a
 * copy at `backend/app/services/tool_ids.json` because its image is built from
 * `./backend` only; a backend test fails if the two differ. Section pins
 * (`secrets`, `notes`, `documents`, `tools`) are registry entries of kind
 * `section`: they can be pinned but are not tools.
 *
 * Pure data, no React and no icons (those are in features/tools/tool-icons.ts),
 * so `npm test` loads it directly.
 */

import TOOL_IDS_JSON from "./tool-ids.json" with { type: "json" };
import type { DetectKind } from "./detect/detect.ts";

export type ToolCategory = "format" | "encode" | "crypto" | "generate" | "files";

export const TOOL_CATEGORIES: { id: ToolCategory; label: string }[] = [
  { id: "format", label: "Format" },
  { id: "encode", label: "Encode" },
  { id: "crypto", label: "Crypto" },
  { id: "generate", label: "Generate" },
  { id: "files", label: "Files" },
];

/** What a tool page focuses when it opens: its text input, its drop zone, or its first option. */
export type FocusTarget = "text" | "file" | "options";

export interface ToolEntry {
  kind: "tool";
  id: string;
  title: string;
  description: string;
  category: ToolCategory;
  focusTarget: FocusTarget;
  /** A sample input: Home's example chips, "Try an example" and the fixtures use it. */
  example?: string;
  /** The detect() kind this tool opens for, if any. */
  detectKind?: DetectKind;
  /** Extra palette search words. */
  keywords: string[];
}

export interface SectionEntry {
  kind: "section";
  id: "secrets" | "notes" | "documents" | "tools";
  title: string;
  description: string;
  href: string;
}

export type RegistryEntry = ToolEntry | SectionEntry;

const SAMPLE_JWT =
  "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJmb3JnZS11c2VyIiwibmFtZSI6IkFkYSIsImV4cCI6MTk5OTk5OTk5OX0.0bWO4Zz1wQXbCXvOAVHLZb0iuiQrq38YtWx3fxygRHI";

const TOOLS: Omit<ToolEntry, "kind">[] = [
  // Format
  { id: "json", title: "JSON", description: "Format, minify, and validate", category: "format", focusTarget: "text", example: '{"name":"forge","tags":["vault","notes"],"port":8585}', detectKind: "json", keywords: ["prettify", "minify", "validate"] },
  { id: "yaml", title: "YAML", description: "Convert between YAML and JSON", category: "format", focusTarget: "text", example: "name: forge\ntags:\n  - vault\n  - notes\n", keywords: ["yml"] },
  { id: "xml", title: "XML", description: "Convert between XML and JSON", category: "format", focusTarget: "text", example: '<forge>\n  <tool id="1">json</tool>\n</forge>', keywords: [] },
  { id: "csv", title: "CSV", description: "Convert between CSV and JSON", category: "format", focusTarget: "text", example: "name,role\nAda,Engineer\nGrace,Admiral", keywords: ["spreadsheet", "table"] },
  { id: "diff", title: "Diff viewer", description: "Line-by-line comparison", category: "format", focusTarget: "text", example: "line one\nline two\nline three", keywords: ["compare"] },
  { id: "regex", title: "Regex tester", description: "Live match highlighting and capture groups", category: "format", focusTarget: "text", example: "Contact: forge@example.com or admin@forge.dev", keywords: ["regular expression", "match"] },
  { id: "cron", title: "Cron parser", description: "Explain a cron expression and preview upcoming runs (UTC)", category: "format", focusTarget: "text", example: "*/15 * * * *", detectKind: "cron", keywords: ["schedule", "crontab"] },
  { id: "timestamp", title: "Timestamp converter", description: "Unix epoch, ISO 8601, and local time", category: "format", focusTarget: "text", example: "1700000000", detectKind: "timestamp", keywords: ["epoch", "unix", "date", "time"] },
  { id: "timezone", title: "Timezone converter", description: "See one moment in time across zones", category: "format", focusTarget: "options", keywords: ["tz", "utc"] },
  { id: "color", title: "Color picker", description: "Convert between HEX, RGB, and HSL", category: "format", focusTarget: "text", example: "#6366f1", keywords: ["colour", "rgb", "hsl", "hex"] },
  // Encode
  { id: "base64", title: "Base64", description: "Encode or decode text", category: "encode", focusTarget: "text", example: "aGVsbG8gZnJvbSBmb3JnZQ==", detectKind: "base64", keywords: ["encode", "decode", "b64"] },
  { id: "url_encode", title: "URL encode / decode", description: "Percent-encode text for use in a URL", category: "encode", focusTarget: "text", example: "hello%20world%21%20%3F", detectKind: "url-encoded", keywords: ["percent", "uri", "escape"] },
  { id: "unicode", title: "Unicode inspector", description: "Code points and JS escape sequence for each character", category: "encode", focusTarget: "text", example: "café 👋", keywords: ["code point", "utf-8", "emoji"] },
  { id: "qr", title: "QR code", description: "Generate a QR code from any text or URL", category: "encode", focusTarget: "text", example: "https://forge.local", keywords: ["barcode"] },
  // Crypto
  { id: "hash", title: "Hash", description: "Digest and verify text against a known hash", category: "crypto", focusTarget: "text", example: "hello world", keywords: ["sha256", "md5", "sha1", "digest"] },
  { id: "checksum", title: "Checksum & file hash", description: "SHA-1/256/384/512, computed locally in your browser", category: "crypto", focusTarget: "text", example: "hello world", keywords: ["sha", "file hash", "integrity"] },
  { id: "jwt", title: "JWT decoder", description: "Inspect a JWT's header and payload (no signature check)", category: "crypto", focusTarget: "text", example: SAMPLE_JWT, detectKind: "jwt", keywords: ["json web token", "bearer", "decode"] },
  { id: "jwt_verify", title: "JWT verifier", description: "Check a JWT's signature against a secret", category: "crypto", focusTarget: "text", example: SAMPLE_JWT, keywords: ["json web token", "signature", "hmac"] },
  { id: "jwt_build", title: "JWT builder", description: "Sign a new JWT", category: "crypto", focusTarget: "options", keywords: ["json web token", "sign"] },
  { id: "aes", title: "AES-256-GCM", description: "Passphrase-based authenticated encryption", category: "crypto", focusTarget: "text", example: "meet at noon", keywords: ["encrypt", "decrypt", "symmetric"] },
  { id: "rsa", title: "RSA", description: "Keypair generation and OAEP encryption", category: "crypto", focusTarget: "options", keywords: ["keypair", "public key", "encrypt"] },
  { id: "ecc", title: "ECDSA (P-256)", description: "Keypair generation, signing, and verification", category: "crypto", focusTarget: "options", keywords: ["ecc", "elliptic", "sign"] },
  { id: "entropy", title: "Entropy estimator", description: "Estimate a string's guessing resistance", category: "crypto", focusTarget: "text", example: "correct horse battery staple", keywords: ["password strength"] },
  // Generate
  { id: "password", title: "Password generator", description: "Cryptographically random, generated server-side", category: "generate", focusTarget: "options", keywords: ["passphrase", "random"] },
  { id: "uuid", title: "UUID generator", description: "v4 (random) and v7 (time-ordered)", category: "generate", focusTarget: "options", keywords: ["guid", "id"] },
  { id: "nanoid", title: "NanoID generator", description: "Compact, URL-safe unique ID", category: "generate", focusTarget: "options", keywords: ["id"] },
  { id: "random_bytes", title: "Random bytes", description: "Raw entropy for keys and salts", category: "generate", focusTarget: "options", keywords: ["salt", "key"] },
  { id: "api_key", title: "API key generator", description: "Prefixed, URL-safe token", category: "generate", focusTarget: "options", keywords: ["token"] },
  { id: "jwt_secret", title: "JWT / HMAC secret", description: "Base64url signing secret", category: "generate", focusTarget: "options", keywords: ["signing key", "hmac"] },
  // Files
  { id: "file_convert", title: "Document converter", description: "Convert PDF, Office, audio and more to Markdown", category: "files", focusTarget: "file", keywords: ["pdf", "docx", "markdown", "ingest", "upload"] },
];

export const TOOL_ENTRIES: ToolEntry[] = TOOLS.map((tool) => ({ kind: "tool", ...tool }));

export const SECTION_ENTRIES: SectionEntry[] = [
  { kind: "section", id: "secrets", title: "Secrets", description: "Encrypted secrets", href: "/secrets" },
  { kind: "section", id: "notes", title: "Notes", description: "Sticky note board", href: "/notes" },
  { kind: "section", id: "documents", title: "Documents", description: "Rich text editor, history & export", href: "/documents" },
  { kind: "section", id: "tools", title: "Tools", description: "Every tool in one list", href: "/tools" },
];

/** The committed ID list; the registry above must cover exactly these. */
export const TOOL_IDS: string[] = TOOL_IDS_JSON as string[];

const BY_ID = new Map<string, RegistryEntry>([...TOOL_ENTRIES, ...SECTION_ENTRIES].map((entry) => [entry.id, entry]));

export function getEntry(id: string): RegistryEntry | undefined {
  return BY_ID.get(id);
}

export function getTool(id: string): ToolEntry | undefined {
  const entry = BY_ID.get(id);
  return entry?.kind === "tool" ? entry : undefined;
}

/** `/tools/url-encode` for `url_encode`. */
export function toolHref(id: string): string {
  return `/tools/${id.replace(/_/g, "-")}`;
}

/** The tool for a `/tools/<slug>` URL segment. */
export function toolFromSlug(slug: string): ToolEntry | undefined {
  return getTool(slug.replace(/-/g, "_"));
}

export function entryHref(entry: RegistryEntry): string {
  return entry.kind === "tool" ? toolHref(entry.id) : entry.href;
}

/** The tool Home opens for a detected kind, if there is one. */
export function toolForKind(kind: DetectKind): ToolEntry | undefined {
  return TOOL_ENTRIES.find((tool) => tool.detectKind === kind);
}

// --- per-kind actions on Home's detected panel ------------------------------------

export type DetectAction =
  | { type: "open"; toolId: string; label: string }
  | { type: "copy"; field: string; label: string }
  | { type: "save-secret"; label: string }
  | { type: "save-note"; label: string };

export interface KindActions {
  /** The one primary button; Enter runs it. Never a storage action. */
  primary: DetectAction;
  secondary: DetectAction[];
  /** Always last, never primary, never run by a bare Enter. */
  storage: DetectAction[];
}

const open = (toolId: string, title: string): DetectAction => ({ type: "open", toolId, label: `Open in ${title}` });
const copy = (field: string, label: string): DetectAction => ({ type: "copy", field, label });
const SAVE_SECRET: DetectAction = { type: "save-secret", label: "Save as secret" };
const SAVE_NOTE: DetectAction = { type: "save-note", label: "Save as note" };

export const KIND_ACTIONS: Record<DetectKind, KindActions> = {
  jwt: { primary: open("jwt", "JWT tool"), secondary: [copy("Payload", "Copy payload"), open("jwt_verify", "JWT verifier")], storage: [SAVE_SECRET] },
  pem: { primary: copy("Body", "Copy body"), secondary: [], storage: [SAVE_SECRET] },
  cron: { primary: open("cron", "Cron parser"), secondary: [copy("Meaning", "Copy meaning")], storage: [] },
  uuid: { primary: copy("Lowercase", "Copy lowercase"), secondary: [open("uuid", "UUID generator")], storage: [] },
  connection: { primary: copy("Host", "Copy host"), secondary: [], storage: [SAVE_SECRET] },
  env: { primary: copy("__keys", "Copy variable names"), secondary: [], storage: [SAVE_SECRET] },
  timestamp: { primary: open("timestamp", "Timestamp converter"), secondary: [copy("UTC", "Copy ISO time"), copy("Unix seconds", "Copy Unix seconds")], storage: [] },
  json: { primary: open("json", "JSON tool"), secondary: [copy("Formatted", "Copy formatted")], storage: [SAVE_NOTE] },
  base64: { primary: open("base64", "Base64 tool"), secondary: [copy("Decoded", "Copy decoded")], storage: [] },
  hex: { primary: copy("As text", "Copy as text"), secondary: [open("hash", "Hash tool")], storage: [] },
  "url-encoded": { primary: open("url_encode", "URL tool"), secondary: [copy("Decoded", "Copy decoded")], storage: [] },
  text: { primary: copy("__input", "Copy text"), secondary: [], storage: [SAVE_NOTE, SAVE_SECRET] },
};

// --- palette search ---------------------------------------------------------------

/** Registry entries whose title, description or keywords contain every query word. */
export function searchRegistry(query: string, entries: RegistryEntry[] = [...TOOL_ENTRIES, ...SECTION_ENTRIES]): RegistryEntry[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return entries.filter((entry) => {
    const haystack = [entry.title, entry.description, ...(entry.kind === "tool" ? entry.keywords : [])].join(" ").toLowerCase();
    return words.every((word) => haystack.includes(word));
  });
}

// --- legacy URLs --------------------------------------------------------------------

/** The old `?tab=` values of /developer-toolkit, and the category each lands on. */
const LEGACY_TAB_CATEGORY: Record<string, ToolCategory> = {
  generators: "generate",
  crypto: "crypto",
  utilities: "format",
};

/**
 * Where an old Converter or Developer Toolkit URL goes now. Both old pages
 * listed several tools, so a URL lands on the Tools page with the old page's
 * category preselected; `tab` values that no longer exist land there too.
 */
export function legacyRedirect(page: "converters" | "developer-toolkit", tab: string | null): string {
  if (page === "converters") return "/tools?from=converters";
  const category = tab ? LEGACY_TAB_CATEGORY[tab] : undefined;
  return category ? `/tools?category=${category}&from=developer-toolkit` : "/tools?from=developer-toolkit";
}
