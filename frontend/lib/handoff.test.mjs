import { test } from "node:test";
import assert from "node:assert/strict";
import { setHandoff, takeHandoff, clearHandoff, pendingHandoffTool, HANDOFF_TTL_MS } from "./handoff.ts";

test("a hand-off is read once by its own tool", () => {
  setHandoff("jwt", "abc", 0);
  assert.deepEqual(takeHandoff("json", 1), { status: "none" });
  assert.equal(pendingHandoffTool(), "jwt");
  assert.deepEqual(takeHandoff("jwt", 1), { status: "ok", value: "abc" });
  assert.deepEqual(takeHandoff("jwt", 2), { status: "none" });
});

test("a hand-off past 60 s reads as expired and is gone", () => {
  setHandoff("jwt", "abc", 0);
  assert.deepEqual(takeHandoff("jwt", HANDOFF_TTL_MS + 1), { status: "expired" });
  assert.equal(pendingHandoffTool(), null);
});

test("clear drops it", () => {
  setHandoff("cron", "* * * * *", 0);
  clearHandoff();
  assert.deepEqual(takeHandoff("cron", 1), { status: "none" });
});

test("peek leaves the hand-off in place", async () => {
  const { peekHandoff } = await import("./handoff.ts");
  setHandoff("json", "{}", 0);
  assert.deepEqual(peekHandoff("json", 1), { status: "ok", value: "{}" });
  assert.deepEqual(peekHandoff("json", HANDOFF_TTL_MS + 1), { status: "expired" });
  assert.equal(pendingHandoffTool(), "json");
  clearHandoff();
});
