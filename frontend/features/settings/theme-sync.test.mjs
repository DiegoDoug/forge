// The server's theme against the browser's own copy: `npm test`.

import assert from "node:assert/strict";
import { test } from "node:test";

import { themeToApply } from "./theme-sync.ts";

test("the server's theme wins when it differs from the browser's", () => {
  assert.equal(themeToApply("light", "dark"), "light");
  assert.equal(themeToApply("system", "light"), "system");
  assert.equal(themeToApply("dark", undefined), "dark", "a browser with no choice yet takes the server's");
});

test("nothing to apply when they agree, or the server has nothing usable", () => {
  assert.equal(themeToApply("dark", "dark"), null);
  assert.equal(themeToApply(undefined, "light"), null, "not loaded (or failed): keep the local copy");
  assert.equal(themeToApply(null, "light"), null);
  assert.equal(themeToApply("sepia", "light"), null, "an unknown stored value is ignored");
});
