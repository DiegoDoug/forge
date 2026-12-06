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

### Retention setting in Settings UI

**What:** Show and edit `agent_event_retention_days` in Settings instead of only the `FORGE_AGENT_EVENT_RETENTION_DAYS` environment variable.

**Why:** Changing retention today means editing `.env` and restarting.

**Context:** Deferred by the autoplan CEO review (E4) of `docs/designs/agent-tools-and-retention.md`. Start from the setting in `backend/app/core/config.py` and the Settings page.

**Effort:** M
**Priority:** P3
**Depends on:** agent timeline retention shipped

### Undo or trash for agent writes and deletes

**What:** Keep notes and documents a project-bound agent deletes in a trash (or keep a snapshot) so the user can restore them; record the item's title in delete/update events; consider a per-token delete rate limit.

**Why:** A bound token with `forge:delete` can delete any note or document in its project, including human-written ones, and events carry no content.

**Context:** Deferred by the autoplan CEO review (E5, taste decisions d2/d3) of `docs/designs/agent-tools-and-retention.md`. Deletes today go through `notes_service.delete_note` / documents equivalent with no soft delete.

**Effort:** L
**Priority:** P2
**Depends on:** bound-token write tools shipped

### Timeline rows link to the item they mention

**What:** Make a timeline row for a note/document/link event open that item, with a clear state when it was deleted.

**Why:** "Updated a note" without a way to see which note is hard to audit.

**Context:** Deferred by the autoplan CEO review (E6). Rows carry `ref_type`/`ref_id`; `frontend/features/agent-sessions/timeline.tsx` renders them.

**Effort:** S
**Priority:** P3
**Depends on:** bound-token write tools shipped

## Design

### Write DESIGN.md (via /design-consultation)

**What:** One DESIGN.md capturing Forge's palette, type scale, spacing, motion durations/easings, icon sizes and component rules.

**Why:** The Agent Sessions design review (5A) had to rebuild the component/token mapping by hand; future reviews and agents should calibrate against one file.

**Context:** Start from `forge-docs/05_DESIGN_SYSTEM.md` (open TODOs: color table, icon sizing, motion table), `forge-docs/04_UI_GUIDELINES.md`, the `--forge-*` tokens in `frontend/app/globals.css`, and the Phase 09 layout invariants.

**Effort:** S
**Priority:** P3
**Depends on:** None

## Completed
