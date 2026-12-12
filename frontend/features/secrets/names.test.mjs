// Regression: ISSUE-001 — the held-paste chip showed "Invalid request" for a
// name over 200 characters instead of saying what was wrong.
// Found by /qa on 2026-12-11
// Report: .gstack/qa-reports/run-20261211T234733Z/qa-report-forge-2026-12-11.md
import { test } from "node:test";
import assert from "node:assert/strict";

import { SECRET_NAME_MAX, secretNameProblem } from "./names.ts";

test("a secret name must be non-empty and at most 200 characters, as the API accepts", () => {
  assert.equal(SECRET_NAME_MAX, 200);
  assert.equal(secretNameProblem("db-url"), null);
  assert.equal(secretNameProblem("n".repeat(200)), null);
  assert.equal(secretNameProblem(""), "Give the secret a name.");
  assert.equal(secretNameProblem("   "), "Give the secret a name.");
  assert.equal(secretNameProblem("n".repeat(250)), "Names can be up to 200 characters (this one has 250).");
});
