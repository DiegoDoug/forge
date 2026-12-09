import { test } from "node:test";
import assert from "node:assert/strict";
import { decideCopy } from "./copy-guard.ts";

// docs/designs/forge-front-door.md DX6: a masked field is copied only after Reveal.
const PEM = [
  { label: "Type", value: "PRIVATE KEY" },
  { label: "Body", value: "MIIEvQ-synthetic-body", sensitive: true, block: true },
];

test("a masked field is revealed first, not copied", () => {
  assert.deepEqual(decideCopy(PEM, "Body", "raw", []), { kind: "reveal", label: "Body" });
});

test("a revealed sensitive field copies its value", () => {
  assert.deepEqual(decideCopy(PEM, "Body", "raw", ["Body"]), { kind: "copy", value: "MIIEvQ-synthetic-body" });
});

test("a plain field copies at once", () => {
  assert.deepEqual(decideCopy(PEM, "Type", "raw", []), { kind: "copy", value: "PRIVATE KEY" });
});

test("the whole input and the key list copy without Reveal: neither is masked", () => {
  assert.deepEqual(decideCopy(PEM, "__input", "raw", []), { kind: "copy", value: "raw" });
  assert.deepEqual(decideCopy(PEM, "__keys", "raw", []), { kind: "copy", value: "Type\nBody" });
});

test("an unknown field copies nothing", () => {
  assert.deepEqual(decideCopy(PEM, "Nope", "raw", []), { kind: "none" });
});
