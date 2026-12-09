import { test } from "node:test";
import assert from "node:assert/strict";
import { setHandoff, peekHandoff, clearHandoff, pendingHandoffTool, HANDOFF_TTL_MS } from "./handoff.ts";

// The tool page reads with peekHandoff at render and calls clearHandoff once mounted.
test("a hand-off is for its own tool, and gone once cleared", () => {
  setHandoff("jwt", "abc", 0);
  assert.deepEqual(peekHandoff("json", 1), { status: "none" });
  assert.equal(pendingHandoffTool(), "jwt");
  assert.deepEqual(peekHandoff("jwt", 1), { status: "ok", value: "abc" });
  clearHandoff();
  assert.deepEqual(peekHandoff("jwt", 2), { status: "none" });
});

test("a hand-off past 60 s reads as expired", () => {
  setHandoff("jwt", "abc", 0);
  assert.deepEqual(peekHandoff("jwt", HANDOFF_TTL_MS + 1), { status: "expired" });
  clearHandoff();
  assert.equal(pendingHandoffTool(), null);
});

test("peek leaves the hand-off in place", () => {
  setHandoff("json", "{}", 0);
  assert.deepEqual(peekHandoff("json", 1), { status: "ok", value: "{}" });
  assert.deepEqual(peekHandoff("json", 1), { status: "ok", value: "{}" });
  assert.equal(pendingHandoffTool(), "json");
  clearHandoff();
});
