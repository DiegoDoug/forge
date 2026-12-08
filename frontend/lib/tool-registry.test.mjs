import { test } from "node:test";
import assert from "node:assert/strict";
import {
  TOOL_ENTRIES, TOOL_IDS, SECTION_ENTRIES, KIND_ACTIONS, getTool, toolHref, toolFromSlug,
  toolForKind, searchRegistry, legacyRedirect,
} from "./tool-registry.ts";
import { detect } from "./detect/detect.ts";

const NOW = new Date(Date.UTC(2026, 0, 1));

test("registry covers exactly the committed tool IDs", () => {
  assert.deepEqual(TOOL_ENTRIES.map((t) => t.id).sort(), [...TOOL_IDS].sort());
  assert.equal(new Set(TOOL_IDS).size, TOOL_IDS.length);
});

test("section IDs never collide with tool IDs", () => {
  for (const s of SECTION_ENTRIES) assert.equal(getTool(s.id), undefined, s.id);
});

test("every text tool's example is detected as its own kind first", () => {
  for (const tool of TOOL_ENTRIES.filter((t) => t.detectKind)) {
    assert.ok(tool.example, `${tool.id} has an example`);
    const { candidates } = detect(tool.example, NOW);
    assert.equal(candidates[0]?.kind, tool.detectKind, `${tool.id} example → ${candidates[0]?.kind}`);
  }
});

test("each detect kind has actions; storage is never primary; open targets exist", () => {
  for (const [kind, actions] of Object.entries(KIND_ACTIONS)) {
    assert.ok(!["save-secret", "save-note"].includes(actions.primary.type), kind);
    for (const a of [actions.primary, ...actions.secondary, ...actions.storage]) {
      if (a.type === "open") assert.ok(getTool(a.toolId), `${kind} → ${a.toolId}`);
    }
    if (actions.primary.type === "open") assert.equal(toolForKind(kind)?.id, actions.primary.toolId, kind);
  }
});

test("slugs round-trip", () => {
  for (const t of TOOL_ENTRIES) assert.equal(toolFromSlug(toolHref(t.id).slice("/tools/".length))?.id, t.id);
  assert.equal(toolHref("url_encode"), "/tools/url-encode");
  assert.equal(toolFromSlug("nope"), undefined);
});

test("palette search matches titles and keywords", () => {
  assert.ok(searchRegistry("epoch").some((e) => e.id === "timestamp"));
  assert.ok(searchRegistry("jwt").some((e) => e.id === "jwt_verify"));
  assert.deepEqual(searchRegistry("   "), []);
});

test("legacy URLs land on the Tools page with the old category", () => {
  assert.equal(legacyRedirect("developer-toolkit", "generators"), "/tools?category=generate&from=developer-toolkit");
  assert.equal(legacyRedirect("developer-toolkit", "bogus"), "/tools?from=developer-toolkit");
  assert.equal(legacyRedirect("converters", null), "/tools?from=converters");
});
