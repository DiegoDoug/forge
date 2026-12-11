import { test } from "node:test";
import assert from "node:assert/strict";

import {
  clearFilters,
  hasActiveFilters,
  itemState,
  legacyRedirect,
  readSpaceParams,
  spaceHref,
  switchView,
} from "./space.ts";

const read = (qs) => readSpaceParams(new URLSearchParams(qs));

test("defaults to the list of everything", () => {
  assert.deepEqual(read(""), { view: "list", type: "all", tagIds: [], projectId: null, open: null, doc: null });
  assert.equal(spaceHref(read("")), "/notes");
});

test("round-trips list filters", () => {
  const qs = "type=document&tag_id=a&tag_id=b&project_id=p&doc=d1";
  assert.equal(spaceHref(read(qs)), `/notes?${qs}`);
});

test("an unknown type falls back to all", () => {
  assert.equal(read("type=secret").type, "all");
});

test("board view always shows notes and drops an open document", () => {
  const state = read("view=board&type=document&doc=d1&open=n1");
  assert.equal(state.type, "note");
  assert.equal(state.doc, null);
  assert.equal(spaceHref(state), "/notes?view=board&open=n1");
});

test("the search text never reaches the URL", () => {
  const state = read("q=hunter2&type=note");
  assert.equal(spaceHref(state), "/notes?type=note");
});

test("choosing Board sets Notes; leaving it restores the earlier type", () => {
  const list = read("type=document&doc=d1");
  const board = switchView(list, "board", list.type);
  assert.equal(board.type, "note");
  assert.equal(board.doc, null);
  const back = switchView(board, "list", "document");
  assert.equal(back.type, "document");
  assert.equal(back.view, "list");
});

test("rows open notes on the board and documents in the editor pane", () => {
  const state = read("tag_id=t");
  assert.equal(spaceHref(itemState(state, { type: "note", id: "n1" })), "/notes?view=board&tag_id=t&open=n1");
  assert.equal(spaceHref(itemState(state, { type: "document", id: "d1" })), "/notes?tag_id=t&doc=d1");
});

test("active filters and Clear filters", () => {
  assert.equal(hasActiveFilters(read(""), ""), false);
  assert.equal(hasActiveFilters(read(""), "  x "), true);
  assert.equal(hasActiveFilters(read("project_id=p"), ""), true);
  // Notes is implied by Board view, so it is not a filter there.
  assert.equal(hasActiveFilters(read("view=board"), ""), false);
  assert.deepEqual(clearFilters(read("type=note&tag_id=a&project_id=p&doc=d")), read("doc=d"));
  assert.equal(clearFilters(read("view=board&tag_id=a")).type, "note");
});

test("old Documents links open the document in the Notes space", () => {
  assert.equal(
    legacyRedirect("documents", new URLSearchParams("open=d1&project_id=p")),
    "/notes?type=document&project_id=p&doc=d1",
  );
  assert.equal(legacyRedirect("documents", new URLSearchParams("")), "/notes?type=document");
});

test("old Knowledge links keep their filters but drop the query", () => {
  assert.equal(
    legacyRedirect("knowledge", new URLSearchParams("q=hunter2&type=note&tag_id=a&project_id=p")),
    "/notes?type=note&tag_id=a&project_id=p",
  );
});
