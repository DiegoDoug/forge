# TODOS

## Agent Sessions

### Re-add deferred MCP tools for project-bound tokens

**What:** Add `forge_create/update/delete_note`, `forge_create/update/delete_document`, `forge_link_items`, `forge_unlink_items` and project tools back to the project-bound allowlist, one at a time, each with its project filter and a cross-project test.

**Why:** In Agent Sessions v1, project-bound agents can capture memory and read notes but cannot edit or delete notes and documents or link items.

**Context:** Deferred by eng review D2 (`docs/designs/agent-home-base.md`). The allowlist lives in the `ForgeMCPServer.call_tool` override (D17); the iterate-every-registered-tool test fails closed, so each tool must be added to the list explicitly with its filter.

**Effort:** M
**Priority:** P2
**Depends on:** Agent Sessions v1 shipped

### Retention for the agent timeline (`agent_events`)

**What:** Prune or archive `agent_events` rows older than a configurable age (default 90 days).

**Why:** Every agent action adds a timeline row; without retention the table grows forever.

**Context:** Added by the Agent Sessions v1 eng review (D25, `docs/designs/agent-home-base.md`). D7 created the `agent_events` table; D20 added a lifespan-started sweeper that can host the prune step. Start there: add a setting, extend the sweeper, test with injected time.

**Effort:** S
**Priority:** P3
**Depends on:** Agent Sessions v1 shipped

## Design

### Write DESIGN.md (via /design-consultation)

**What:** One DESIGN.md capturing Forge's palette, type scale, spacing, motion durations/easings, icon sizes and component rules.

**Why:** The Agent Sessions design review (5A) had to rebuild the component/token mapping by hand; future reviews and agents should calibrate against one file.

**Context:** Start from `forge-docs/05_DESIGN_SYSTEM.md` (open TODOs: color table, icon sizing, motion table), `forge-docs/04_UI_GUIDELINES.md`, the `--forge-*` tokens in `frontend/app/globals.css`, and the Phase 09 layout invariants.

**Effort:** S
**Priority:** P3
**Depends on:** None

## Completed
