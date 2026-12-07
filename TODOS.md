# TODOS

## Agent Sessions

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

### Re-check auth on the live Agent Sessions stream

**What:** Re-check the browser session on each ping of `GET /api/agent-sessions/stream`, or close open streams on lock/logout.

**Why:** The stream checks auth only when it connects; after the session expires or the user locks Forge it keeps sending grant, session and token ids and states (never secret values) until it disconnects.

**Context:** Found by the /gstack-ship adversarial review (2026-12-07). `backend/app/api/routes/agent_sessions.py` (stream route).

**Effort:** S
**Priority:** P3
**Depends on:** None

### Guard the MCP tool-list filter against SDK changes

**What:** Pin the `mcp` minor version, or add a test that fails if `ForgeMCPServer._handle_list_tools` / `_handle_list_resources` stop being called.

**Why:** They override private methods of the MCP SDK; a renamed method would silently stop filtering what each token sees listed (calls stay enforced by the allowlist in `call_tool`).

**Context:** Found by the /gstack-ship adversarial review (2026-12-07). `backend/app/mcp/server.py`.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Cheaper idle work in the agent sweeper and call path

**What:** In `expire_due`, check for due grants with a read before opening `BEGIN IMMEDIATE`; in `http_call`, check the per-session call slot before `_plan_call` (which touches the session and decrypts the secret).

**Why:** The sweeper takes SQLite's write lock every 5 seconds even when nothing is due, and a call that will be refused as busy still takes the write lock and decrypts first.

**Context:** Found by the /gstack-ship adversarial review (2026-12-07). `backend/app/services/agent_sessions/service.py`.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Narrow the bootstrap token once setup is done

**What:** Once any persistent token exists, refuse bootstrap-created tokens (or turn bootstrap off by default), and consider keeping `GET`/`DELETE /api/mcp/tokens` to the browser session.

**Why:** Bootstrap is on by default. Whoever holds it can create an unbound token (never `forge:secrets`) that Deny & end session doesn't pause, and can list or revoke tokens. Today the docs tell users to keep it out of agents' environments and switch it off after setup.

**Context:** Found by the /gstack-ship adversarial and red-team reviews (2026-12-07). `backend/app/api/routes/mcp_tokens.py`; headless first-run provisioning relies on these routes, so keep a path for it.

**Effort:** S
**Priority:** P2
**Depends on:** None

### Tell the agent when a call was sent but its response couldn't be read

**What:** When the upstream request ran but decoding the response failed (`unsupported_encoding`, decoded body over 10 MiB, corrupt gzip/br), say in the error that the request was sent and give the upstream status, or use a distinct code such as `response_unreadable`.

**Why:** Today the agent gets only an error code, so it may retry a POST/PUT/DELETE that already took effect. The timeline records the status, but the agent never sees it.

**Context:** Found by the /gstack-ship adversarial review (2026-12-07). `backend/app/services/agent_sessions/service.py` (after `_scrub.scrub` in the call path).

**Effort:** S
**Priority:** P2
**Depends on:** None

### Revoke grants when a secret's auth settings or value change

**What:** In `set_agent_access`, also revoke live grants when `auth_style`, `auth_header`, `basic_role` or `basic_username` changes; decide whether rotating the value in `update_secret` should revoke them too.

**Why:** Today only turning access off or removing a host revokes grants, so an approved grant keeps sending the key in a new form (or a new key) to the same host for up to 60 minutes without a new approval.

**Context:** Found by the /gstack-ship adversarial review (2026-12-07). `backend/app/services/secrets/service.py` (`set_agent_access`, `update_secret`). Product call: which changes need a fresh approval.

**Effort:** S
**Priority:** P2
**Depends on:** None

### Cap concurrent grant-status waits per session

**What:** Give `forge_grant_status(wait_seconds=…)` a per-session slot, like the call slot, so an agent can't open waits without limit.

**Why:** Each wait adds an event-bus subscriber, and `publish` loops over all of them, so many parallel waits slow every publish, the browser's live stream included.

**Context:** Found by the /gstack-ship adversarial review (2026-12-07). `backend/app/services/agent_sessions/service.py`, `_events.py`.

**Effort:** S
**Priority:** P3
**Depends on:** None

### Show one Paused entry per paused token

**What:** In the sessions list, group paused sessions by token and show only each paused token's latest session under Paused; older ones go under Recent. Add a test with two sessions on one paused token.

**Why:** A paused token that ran several sessions appears once per session, though the API promises the last session of every paused token.

**Context:** Found by the /gstack-ship specialist review (2026-12-07). `frontend/features/agent-sessions/api.ts` (`groupSessions`), `backend/app/api/routes/agent_sessions.py` (list route).

**Effort:** S
**Priority:** P3
**Depends on:** None

## Completed

### Re-add deferred MCP tools for project-bound tokens

Project-bound tokens can now create, update and delete notes and documents, link and unlink items, list their own project and update it (archiving refused). Every write is checked against the token's project, and outside ids give the same error as unknown ones. Each write records a timeline event. `forge_create_project` stays refused.
**Completed:** 2026-12-07 (branch `claude/eloquent-euler-khs3ta`, plan `docs/designs/agent-tools-and-retention.md`)

### Retention for the agent timeline (`agent_events`)

`FORGE_AGENT_EVENT_RETENTION_DAYS` (default 90, 0 keeps everything) drives an hourly prune in the existing sweeper, in small batches that never delete the newest row. Migration 0013 adds the `created_at` index. The timeline says when older events were removed.
**Completed:** 2026-12-07 (branch `claude/eloquent-euler-khs3ta`)

### Write DESIGN.md (via /design-consultation)

`DESIGN.md` documents the shipped design system (OKLCH tokens, Geist, spacing, motion, components); CLAUDE.md points UI work at it.
**Completed:** 2026-12-07 (branch `claude/eloquent-euler-khs3ta`)

### QA fixes for the Docker path and timeline (ISSUE-007, ISSUE-008)

The frontend container listens on `0.0.0.0` so its healthcheck passes (ISSUE-007); timeline summaries wrap between words, not mid-word (ISSUE-008).
**Completed:** 2026-12-07 (branch `claude/eloquent-euler-khs3ta`)
