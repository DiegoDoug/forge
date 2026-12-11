import { test } from "node:test";
import assert from "node:assert/strict";
import { NAV_ITEMS, getSidebarItems, getUtilityNavItems, isNavActive } from "./nav-registry.ts";

test("the sidebar has five primary entries, in order", () => {
  assert.deepEqual(
    getSidebarItems().filter((i) => i.placement === "primary").map((i) => i.title),
    ["Home", "Secrets", "Notes", "Tools", "Agents"],
  );
  assert.deepEqual(getUtilityNavItems().map((i) => i.title), ["Trash", "Settings"]);
});

test("Documents and Knowledge sit right after Notes", () => {
  const titles = getSidebarItems().map((i) => i.title);
  assert.deepEqual(titles.slice(titles.indexOf("Notes"), titles.indexOf("Notes") + 3), ["Notes", "Documents", "Knowledge"]);
});

test("shortcuts are unique", () => {
  const keys = NAV_ITEMS.map((i) => i.shortcut).filter(Boolean);
  assert.equal(new Set(keys).size, keys.length);
});

test("Agents lights up for its sub-pages, Home only for /", () => {
  const agents = NAV_ITEMS.find((i) => i.title === "Agents");
  const home = NAV_ITEMS.find((i) => i.title === "Home");
  assert.ok(isNavActive(agents, "/project-init"));
  assert.ok(isNavActive(agents, "/projects/abc"));
  assert.ok(!isNavActive(home, "/tools"));
  assert.ok(isNavActive(home, "/"));
  const notes = NAV_ITEMS.find((i) => i.title === "Notes");
  assert.ok(!isNavActive(notes, "/notesx"), "prefix match stops at a path segment");
});

test("no retired route is linked", () => {
  for (const href of ["/converters", "/developer-toolkit", "/prompt-studio", "/model-playground"]) {
    assert.ok(!NAV_ITEMS.some((i) => i.href === href), href);
  }
});
