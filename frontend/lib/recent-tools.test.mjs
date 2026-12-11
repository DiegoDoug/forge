import { test } from "node:test";
import assert from "node:assert/strict";
import { readRecentTools, recordRecentTool, clearRecentTools, RECENT_TOOLS_KEY, RECENT_TOOLS_MAX } from "./recent-tools.ts";

function memoryStore() {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
  };
}

test("newest first, deduplicated, capped at 8", () => {
  const store = memoryStore();
  for (const id of ["json", "jwt", "json", "cron", "base64", "hash", "aes", "rsa", "ecc", "uuid", "qr"]) recordRecentTool(id, store);
  const recent = readRecentTools(store);
  assert.equal(recent.length, RECENT_TOOLS_MAX);
  assert.equal(recent[0], "qr");
  assert.equal(new Set(recent).size, recent.length);
});

test("unknown IDs are neither recorded nor read back", () => {
  const store = memoryStore();
  recordRecentTool("prompt_studio", store);
  assert.deepEqual(readRecentTools(store), []);
  store.setItem(RECENT_TOOLS_KEY, JSON.stringify(["json", "gone", 4, "secrets"]));
  assert.deepEqual(readRecentTools(store), ["json", "secrets"]);
  store.setItem(RECENT_TOOLS_KEY, "not json");
  assert.deepEqual(readRecentTools(store), []);
});

test("clear empties it", () => {
  const store = memoryStore();
  recordRecentTool("json", store);
  clearRecentTools(store);
  assert.deepEqual(readRecentTools(store), []);
});
