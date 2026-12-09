import { test } from "node:test";
import assert from "node:assert/strict";
import { insertGates, changeGates, nextGate, LARGE_INSERT_CHARS } from "./paste-gate.ts";

test("paste, drop, yank and replacement inserts gate", () => {
  for (const type of ["insertFromPaste", "insertFromDrop", "insertFromYank", "insertReplacementText"]) {
    assert.equal(insertGates(type, "x"), true, type);
  }
});

test("typing one character does not gate; a long single insert does", () => {
  assert.equal(insertGates("insertText", "a"), false);
  assert.equal(insertGates("insertText", "a".repeat(LARGE_INSERT_CHARS)), true);
  assert.equal(insertGates(undefined, null), false);
});

test("the gate is sticky until the field is empty", () => {
  let gated = nextGate(false, "", "eyJhbGciOiJIUzI1NiJ9", false);
  assert.equal(gated, true);
  gated = nextGate(gated, "eyJhbGciOiJIUzI1NiJ9", "eyJhbGciOiJIUzI1NiJ", false);
  assert.equal(gated, true, "editing keeps it");
  gated = nextGate(gated, "x", "", false);
  assert.equal(gated, false, "emptying releases it");
  assert.equal(nextGate(false, "jw", "jwt", false), false, "typing stays ungated");
  assert.equal(nextGate(false, "jw", "jwt", true), true, "an event can gate");
});

test("change-size fallback", () => {
  assert.equal(changeGates("", "1234567"), false);
  assert.equal(changeGates("", "12345678"), true);
});
