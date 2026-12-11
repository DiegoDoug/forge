import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { TOOL_IDS } from "../../lib/tool-registry.ts";

// tool-components.tsx needs next/dynamic and JSX, so read it as text: every
// registry ID must have exactly one lazy component, and nothing else.
test("every tool ID has one lazy component", () => {
  const source = readFileSync(new URL("./tool-components.tsx", import.meta.url), "utf8");
  const keys = [...source.matchAll(/^  (\w+): dynamic\(/gm)].map((m) => m[1]);
  assert.deepEqual([...keys].sort(), [...TOOL_IDS].sort());
});

test("every registry entry has an icon", () => {
  const source = readFileSync(new URL("./tool-icons.ts", import.meta.url), "utf8");
  for (const id of [...TOOL_IDS, "secrets", "notes", "documents", "tools"]) {
    assert.match(source, new RegExp(`^  ${id}: \\w+,$`, "m"), id);
  }
});
