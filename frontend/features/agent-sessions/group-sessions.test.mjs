// Unit tests for the sessions list grouping: `npm test` (node --test; Node
// strips the TypeScript types of the imported module).

import assert from "node:assert/strict";
import { test } from "node:test";

import { groupSessions } from "./group-sessions.ts";

function session(id, overrides = {}) {
  return {
    id,
    project_id: "p1",
    project_name: "forge",
    token_id: "t1",
    token_name: "claude",
    token_paused: false,
    token_revoked: false,
    client_name: "Claude Code",
    started_at: "2026-12-01T10:00:00Z",
    last_seen_at: "2026-12-01T10:05:00Z",
    ended_at: "2026-12-01T10:05:00Z",
    live: false,
    ...overrides,
  };
}

const ids = (list) => list.map((s) => s.id);

test("a paused token shows only its latest session under Paused; older ones go under Recent", () => {
  const older = session("older", { token_paused: true, started_at: "2026-12-01T09:00:00Z" });
  const latest = session("latest", { token_paused: true, started_at: "2026-12-01T11:00:00Z" });
  // The API lists newest activity first, but the order mustn't matter.
  for (const input of [[latest, older], [older, latest]]) {
    const { live, paused, recent } = groupSessions(input);
    assert.deepEqual(ids(paused), ["latest"]);
    assert.deepEqual(ids(recent), ["older"]);
    assert.deepEqual(ids(live), []);
  }
});

test("each paused token gets one Paused entry", () => {
  const a1 = session("a1", { token_id: "a", token_paused: true, started_at: "2026-12-01T09:00:00Z" });
  const a2 = session("a2", { token_id: "a", token_paused: true, started_at: "2026-12-01T12:00:00Z" });
  const b1 = session("b1", { token_id: "b", token_paused: true, started_at: "2026-12-01T08:00:00Z" });
  const { paused, recent } = groupSessions([a2, b1, a1]);
  assert.deepEqual(ids(paused), ["a2", "b1"]);
  assert.deepEqual(ids(recent), ["a1"]);
});

test("live sessions come first; revoked tokens are never Paused", () => {
  const live = session("live", { token_id: "x", live: true, ended_at: null });
  const revoked = session("revoked", { token_id: "r", token_paused: true, token_revoked: true });
  const done = session("done", { token_id: "y" });
  const groups = groupSessions([live, revoked, done]);
  assert.deepEqual(ids(groups.live), ["live"]);
  assert.deepEqual(ids(groups.paused), []);
  assert.deepEqual(ids(groups.recent), ["revoked", "done"]);
});
