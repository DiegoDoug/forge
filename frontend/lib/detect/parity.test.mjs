// Browser side of the parser parity fixtures: the server side is
// backend/tests/test_parser_parity.py, over the same file.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { decodeJwt, parseCron } from "./parsers.ts";

const fixtures = JSON.parse(readFileSync(new URL("./parity-fixtures.json", import.meta.url), "utf8"));

for (const c of fixtures.jwt) {
  test(`JWT ${c.token.slice(0, 24)}… decodes like the server`, () => {
    const result = decodeJwt(c.token);
    assert.equal(result.ok, c.valid, JSON.stringify(result));
    if (c.valid) {
      assert.deepEqual(result.value.header, c.header);
      assert.deepEqual(result.value.payload, c.payload);
    }
  });
}

for (const c of fixtures.cron) {
  test(`cron "${c.expression}" validity matches the server`, () => {
    assert.equal(parseCron(c.expression).ok, c.valid);
  });
}
