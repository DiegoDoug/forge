import { test } from "node:test";
import assert from "node:assert/strict";
import { createSerialSave } from "./serial-save.ts";

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => ((resolve = res), (reject = rej)));
  return { promise, resolve, reject };
}
const tick = () => new Promise((r) => setTimeout(r, 0));

test("one save at a time; the newest queued value wins", async () => {
  const calls = [];
  const pending = [];
  const shown = [];
  const queue = createSerialSave({
    initial: ["a", "b", "c"],
    save: (v) => { calls.push(v); const d = deferred(); pending.push(d); return d.promise; },
    onShow: (v) => shown.push(v),
    onError: () => assert.fail("no error expected"),
  });
  queue.push(["b", "a", "c"]);
  queue.push(["b", "c", "a"]);
  queue.push(["c", "b", "a"]);
  assert.equal(calls.length, 1, "second and third wait");
  pending[0].resolve();
  await tick();
  assert.deepEqual(calls, [["b", "a", "c"], ["c", "b", "a"]], "the middle one is coalesced away");
  pending[1].resolve();
  await tick();
  assert.equal(queue.busy(), false);
  assert.deepEqual(shown.at(-1), ["c", "b", "a"]);
});

test("a failure shows the last confirmed order and drops the queue", async () => {
  const pending = [];
  const shown = [];
  const errors = [];
  const queue = createSerialSave({
    initial: ["a", "b"],
    save: () => { const d = deferred(); pending.push(d); return d.promise; },
    onShow: (v) => shown.push(v),
    onError: (e) => errors.push(e),
  });
  queue.push(["b", "a"]);
  pending[0].resolve();
  await tick();
  queue.push(["a", "b", "x"]);
  queue.push(["x", "a", "b"]);
  pending[1].reject(new Error("422"));
  await tick();
  assert.equal(pending.length, 2, "the queued value is not sent");
  assert.deepEqual(shown.at(-1), ["b", "a"], "rolled back to the last confirmed order");
  assert.equal(errors.length, 1);
  assert.equal(queue.busy(), false);
});
