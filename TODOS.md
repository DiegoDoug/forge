# TODOS

## Front door (revamp follow-ups)

Deferred from the /autoplan review of `docs/designs/forge-front-door.md` (2026-12-08).

### Secret name matches ignore the project

**What:** `POST /api/secrets/secrets/match` finds secrets by name across the whole vault. When the `.env` import or the paste chip runs inside a project, a same-named secret in another project (or in none) reads as "Exists", and choosing Overwrite changes that other secret.
**Why:** Overwrite is opt-in (Skip is the default), but the table doesn't say which project the match is in, so a user can overwrite the wrong one (ship review, 2026-12-12; deferred by the owner as a product call on how names work across projects).
**Context:** `backend/app/services/secrets/service.py` `match_secrets`, `SecretMatchIn`; callers in `frontend/features/secrets/env-import.tsx` and `held-paste-chip.tsx`. Either scope matches to the import's project or show the match's project in the status cell.
**Effort:** S
**Priority:** P2
**Depends on:** None

### Demo removal deletes items the user tagged `demo`

**What:** Remove demo data hard-deletes every secret, note and document linked to the `demo` tag, trashed ones included, with no undo. Load reuses an existing `demo` tag, so a user's own `demo` items go too.
**Why:** The confirm dialog says so, but "demo" is a natural tag for a user's own demo-environment credentials, and the count it shows includes trashed items (ship final review, 2026-12-12).
**Context:** `backend/app/services/demo.py` `load()` and `remove()`. Record the seeded ids (or use a reserved tag users can't apply) and delete only those; or refuse to load while a `demo` tag exists.
**Effort:** S
**Priority:** P2
**Depends on:** None

### Paste routing: hashes and plain config are not secrets

**What:** A git commit SHA or hex checksum pasted into a note opens the vault chip (two of them open the import table), and a plain `KEY=VALUE` paste such as `PORT=3000` / `DEBUG=true` or `NODE_ENV=production` opens the `.env` import with every row checked.
**Why:** Ordinary developer notes should paste without a prompt; false positives teach users to click through the chip (ship final review, 2026-12-12).
**Context:** `frontend/lib/detect/paste-route.ts`: in `classifyToken` return null for pure hex of hash lengths (`/^[0-9a-f]{7,64}$/i`), as for UUIDs; route a multi-line `KEY=VALUE` paste to the import table only when at least one value classifies (or its name is sensitive). Add both to the "ordinary text pastes as text" test.
**Effort:** S
**Priority:** P2
**Depends on:** None

### `/secrets/match` hardening

**What:** Cap `SecretMatchItemIn.value` length, treat an undecryptable stored secret as "no match" instead of failing the whole batch, and write an activity entry when stored values are compared.
**Why:** Up to 500 unbounded values per request each decrypt every same-named secret; one bad row turns every import status into a failure; a value check leaves no trace while a reveal does (ship final review, 2026-12-12).
**Context:** `backend/app/schemas/secrets.py` (`SecretMatchItemIn`), `backend/app/services/secrets/service.py` `match_secrets`.
**Effort:** S
**Priority:** P3
**Depends on:** None

### Held paste edge cases

**What:** (1) A second paste while a chip or import table is held (not saving) replaces the held paste. (2) If the document pane closes while Move to vault saves, the secret is stored but the marker and the text around it are not inserted. (3) The document editor's DOM resync can move the held paste's insert position. (4) A late name-check response can label renamed rows. (5) `recentItemHref` on Home hand-builds the Notes URL with no test. (6) Move to Trash on a document with an unsaved edit unmounts the pane, whose cleanup then saves to the trashed document and gets a 404; clear the pending edit before deleting. (7) `isHighEntropyToken`'s doc comment now sits above `API_KEY_NAMES` in `frontend/lib/detect/parsers.ts`.
**Why:** Each loses or mislabels a paste in a narrow window; none leaks a value (ship final review, 2026-12-12).
**Context:** `frontend/components/held-paste/use-held-paste.tsx`, `frontend/features/documents/rich-text-editor.tsx`, `frontend/features/documents/document-pane.tsx`, `frontend/features/secrets/env-import.tsx` (match debounce), `frontend/features/home/recent-notes.tsx` (build from `spaceHref(itemState(...))`).
**Effort:** M
**Priority:** P3
**Depends on:** None

### Import table: one status line for "already in the vault"

**What:** After an import, a row whose secret already holds the same value reads "Already there: Already in the vault with this value". Show one phrase instead.
**Why:** The label and its reason say the same thing twice (QA ISSUE-002, 2026-12-11, low).
**Context:** `frontend/features/secrets/env-import.tsx`: the status cell joins the outcome label with `outcome.reason`; drop the reason for the `unchanged` status or shorten it.
**Effort:** S
**Priority:** P3
**Depends on:** None

### Unit test: a failing detect() never logs the input

**What:** Add a unit test that makes `detect()` throw and asserts that no `console` call receives the pasted input.
**Why:** The plan (DX6) requires that a detector crash never echoes a pasted secret into the browser console. The code handles this, but no test pins it.
**Context:** Deferred from plan: docs/designs/forge-front-door.md. Start in `frontend/lib/detect/detect.test.mjs`: stub `console.error` and `console.warn`, force a parser to throw, then check every argument.
**Effort:** S
**Priority:** P1
**Depends on:** None

### Browser E2E for the rest of the front-door plan

**What:** Add E2E coverage for these front-door behaviours:
- Edit pins.
- The position shown for invalid-JSON errors.
- Truncation of a 300 KB paste.
- 375px layout with 44px touch targets.
- axe checks on Home and Tools.
- The drag-drop gate.
- The one-time notice and toast.
- A redirect for an unknown tab.
- Pin order surviving a reload.

**Why:** The plan's test section lists all of these. Today unit tests cover the logic, but none of these flows runs in a real browser.
**Context:** Deferred from plan: docs/designs/forge-front-door.md. Extend `frontend/e2e/front-door.e2e.mjs`, and add a reveal-then-copy check for Home: press Copy on a masked field, check it reveals rather than copies, then paste a new secret and check the field is masked again. That gap came from the ship review.
**Effort:** M
**Priority:** P1
**Depends on:** None

### Pre-landing review follow-ups (M1)

Deferred from the /review of the M1 diff (2026-12-09). Each was checked on disk; none blocks M1.

- **Gate the /search page and the Secrets field.** Pre-existing: a paste into the `/search` page's field or the Secrets page search still goes to the server as a query. Opt both into `SearchField gate`. (S, P2)
- **Pin picker saves can race the reorder queue.** The picker's save goes around `serial-save.ts`, so a picker save during a queued drag can be overwritten, and keys the client does not know are dropped from the saved layout. Route picker saves through the same queue and keep unknown keys. (S, P2)
- **Mask `private_key` inside JSON.** A pasted service-account JSON shows its `private_key` field unmasked in the JSON reading (PEM detection masks it only when the PEM is the whole paste). (S, P2)
- **Copy fallback selects the whole box.** On plain HTTP the copy fallback selects the full input, not the field being copied. (S, P3)
- **Shared Input and Textarea are 14px on phones.** `components/ui/input.tsx` and `textarea.tsx` use `text-base` (14px in this type ramp), which beats the 16px iOS zoom guard in `globals.css`. The Home box is fixed; the shared components are not. (S, P2)
- **State-matrix cells without tests.** From `.gstack/tmp/state-machines.72d43242de71.md`: `serial-save.ts` save-fail rollback and confirm-while-busy (unit), hand-off cleared by navigating away (e2e) and by session end (unit), Home hand-off expiry (unit), and the gate released when a handed-over paste is cleared (e2e). (M, P2)

### Drop Prompt Studio rows after M3

**What:** Add a migration that drops the prompt tables once M3 has shipped.
**Why:** After M1 the prompt rows are unreachable from the UI and MCP; they only take space in backups.
**Context:** The eng review decided to keep them through M3. The migration should refuse to run unless a backup has been taken since the upgrade. Playground run rows stay: Project AI reads them.
**Effort:** S
**Priority:** P3
**Depends on:** M3 shipped

### Prebuilt images on a registry

**What:** Publish backend and frontend images so `docker compose up` pulls instead of building.
**Why:** The first build dominates the clone-to-first-result time (about 10 minutes, estimated); IT-Tools starts in about one.
**Context:** Needs CI to build and push multi-arch images and a compose file that names them. It is a distribution decision, taken with the public-release question after M3.
**Effort:** M
**Priority:** P3
**Depends on:** public release decision

### Hosted demo and TLS profile

**What:** A hosted, read-only demo for recruiters, and a compose profile that serves Forge over TLS.
**Why:** The demo is the fastest path for a portfolio reader. TLS removes the plain-HTTP limits (clipboard, secure-context APIs) and the shared-LAN risk the README will state.
**Context:** The CEO review deferred both (X3, X4, TLS profile). The demo needs seeded data and a lock on writes.
**Effort:** L
**Priority:** P3
**Depends on:** M3 demo data

### RFC 9457 error bodies and doc anchors

**What:** Move the API error envelope to `application/problem+json` with a `type` URL per `AppError.code`.
**Why:** Agents and API clients could then link each error to its doc anchor.
**Context:** Today's envelope is `{"error":{code,message,details}}` (`backend/app/core/errors.py`). This is pre-existing and affects the whole API, so the DX review kept it out of the front-door scope.
**Effort:** M
**Priority:** P4
**Depends on:** None

### Promote a note to a document

**What:** Convert a markdown note into an HTML document, keeping its knowledge links.
**Why:** Notes and documents now share one list, so users will expect to move between the two.
**Context:** It was deferred in office hours because links are keyed by `item_type` + `item_id` and must be rewritten.
**Effort:** M
**Priority:** P4
**Depends on:** M2

## Completed

### Theme from the server

The browser now reads the saved theme (`GET /api/settings/theme`, browser session) after unlock. Precedence: the server's copy is the last choice from any browser, so it wins; the browser's localStorage copy (next-themes) only paints the page until the server answers. `AuthGate` fetches it with the session check and keeps its loading screen up until it is applied, so the app never paints in the old theme; a failed read keeps the browser's copy and doesn't hold the app back. It applies when the server's copy arrives or changes, not when the local copy does (next-themes syncs localStorage across tabs, which could otherwise bounce two tabs), and only the first load waits, so a later refetch (after a backup import) switches the theme in place. Choosing a theme in Settings updates the cached copy with the save; a failed save shows a toast and puts the saved theme back. Nothing needs HTTPS, so plain-HTTP LAN deploys work the same. Tests: `features/settings/theme-sync.test.mjs` (precedence), two API tests in `test_backup_settings.py`, and a browser E2E that records the theme the app shell first renders with (failed before the change). Docs: API.md, Database.md, DESIGN.md (Colors: how the theme is chosen).
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### App settings in backups

Settings backups are now version 2 and carry `settings`: `theme` and `agent_event_retention_days` from `app_config` (null = the env default); the master password hash and setup/creation timestamps are never exported. Import checks the settings before replacing anything (422 `validation_error` and nothing replaced for a bad one, or for an unknown version), applies only the keys present, in the same transaction, and returns a `settings` count; the Settings page also applies a restored theme to the browser and refreshes the retention card. A version 1 bundle (no `settings`) still imports and leaves the current settings alone. `PUT /api/settings/theme` now takes 1-20 characters (the column's size), so every stored theme fits a backup. Tests: `tests/test_backup_settings.py` (export, round trip, null retention, version 1 import, partial settings, bad settings, unknown version, the service's own check, theme length; failed before the change). Docs: API.md, Database.md, Deployment.md. Follow-up: "Theme from the server" (done).
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Trash for browser and unbound-token deletes

Every note and document delete now goes to the 30-day Trash: the browser's `DELETE /api/notes/{id}` and `/api/documents/{id}` and unbound tokens' `forge_delete_note`/`forge_delete_document`, as project-bound tokens' already did. The hard-delete service functions are gone, so only the Trash (Delete forever and the 30-day purge, which remove the item's tags and links too) deletes a row for good. The Trash page says "Deleted in Forge" for browser deletes and names the token otherwise; the Notes and Documents confirm dialogs say "Move to Trash". No migration: a browser delete leaves `deleted_by_token_id` null. Decisions: keep the confirm step on delete (DESIGN.md: no silent destructive actions; the copy now says it is restorable); the Settings backup import stays a whole-database replace, not a delete; the AC7 orphan-link tests now purge the trashed item before checking that no `knowledge_links` row survives.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Show one Paused entry per paused token

The sessions list's Paused group now holds one entry per paused token: its latest session by `started_at`, the same one the list API adds beyond `limit` (`list_paused_sessions`); the token's older sessions go under Recent, and no session of a paused token shows under Live. `groupSessions` moved to `frontend/features/agent-sessions/group-sessions.ts` (no runtime imports) so it can be unit-tested: the frontend now has `npm test` (`node --test` over `features/**/*.test.mjs`, Node 22.18+ type stripping), run in CI. Tests: `group-sessions.test.mjs` (two sessions on one paused token, two paused tokens, revoked/live; failed before the fix), a backend API test with two sessions on one paused token (both listed; with `limit=1` only the latest is added), and a browser E2E flow (one Paused row linking the latest session, the older one under Recent). docs/API.md says the list can be longer than `limit`.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Retention setting in Settings UI

Settings → "Agent timeline retention" shows and edits how long timeline events are kept. Precedence: a value saved there (`app_config.agent_event_retention_days`, migration 0015) overrides `FORGE_AGENT_EVENT_RETENTION_DAYS`; "Use default" clears it (NULL), and 0 keeps everything. Range 0 to 36500 whole days, the same as the env var (422 `validation_error` otherwise, including floats, booleans and strings). `GET`/`PUT /api/settings/agent-event-retention` need the browser session, and the `PUT` also has the `SameOriginDep` CSRF guard. The hourly prune reads the value on every run (no restart), and the session page's "older events were removed" line uses it too. Backups: added afterwards (see "App settings in backups"). The trash's 30-day purge stays fixed. Tests: `tests/test_agent_event_retention_setting.py` (precedence, range, CSRF, auth, the sweeper using a value saved after it started, migration up/down; all failed before the change), plus a browser E2E flow; the two sweeper tests in `test_agent_events_retention.py` now stub the async `_retention_days(db)` instead of the old sync one (same assertions). Docs: Deployment.md, API.md, Database.md, MCP_Usage.md, Security.md, `.env.example`.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Per-token delete rate limit for agent deletes

`forge_delete_note` and `forge_delete_document` now go through `rate_limited_delete` (`app/mcp/tools/_common.py`): a sliding window per token id, in memory, of 10 deletes per 60 seconds. Past that the call fails with `[delete_rate_limited]` (429), nothing is deleted, and the message says how many seconds to wait; a project-bound token's first refusal in each window goes on its timeline as `delete_refused` (naming the item), shown as "Delete refused" in the UI. Deletes that fail for another reason (not found, no `confirm: true`, missing scope) don't use a slot, and a delete that raises gives its slot back. Decision: the limit covers unbound tokens too, since their deletes are permanent. Tool descriptions, docs/MCP_Usage.md, docs/Security.md and threat-model T19 updated.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Guard the MCP tool-list filter against SDK changes

Both: `mcp` is pinned to one minor (`>=2.3,<2.4`) in backend/requirements.txt, and `tests/test_mcp_list_filter_guard.py` fails with a message naming the cause if the SDK drops or changes `MCPServer._handle_list_tools`/`_handle_list_resources` (presence and parameters) or stops routing `tools/list`/`resources/list` through Forge's overrides: it wraps the overrides with call recorders before building a fresh app and checks a project-bound token's lists exclude tools and resources it mustn't see. Checked by renaming the override, which made the test fail with that message.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Re-check auth on the live Agent Sessions stream

`GET /api/agent-sessions/stream` now re-checks the browser session (the same `require_auth` check, in its own short database session) on every ping and, while events keep coming, before an event once `AUTH_CHECK_SECONDS` (10s) have passed since the last check; when it fails the stream ends. Lock and password change also publish an internal `auth_changed` bus message that ends every open stream at once (lock only deletes the browser's cookie copy, so a re-check alone can't see it); the browser's EventSource reconnects and is authenticated like any request. docs/API.md and threat-model T6 updated. Tests: expiry on an idle stream, expiry on a busy stream, and lock.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Narrow the bootstrap token once setup is done

The bootstrap token now creates the first MCP token only: once any token row exists (revoked ones count, so revoking everything doesn't reopen it), `POST /api/mcp/tokens` with it gets 403 `bootstrap_closed`, naming Settings → Claude / MCP access. `GET` and `DELETE /api/mcp/tokens` need the browser session (403 `forbidden` for the bootstrap token). The check and the insert share one `BEGIN IMMEDIATE`, so two concurrent bootstrap requests can't both create a token. Headless first-run provisioning (one curl before anyone unlocks the UI) still works. Decision: first-token-only rather than bootstrap off by default, so the documented headless setup keeps working with no extra step. docs/Security.md, Deployment.md, API.md and `.env.example` updated; MCP test modules that issued one token per test via the bootstrap header now sign in first.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Say "sent" for transport failures after the response started

The transport now notes the status when the host had already answered with a status line before a failure (a raw body over 10 MiB, declared or while streaming; the total timeout; a broken connection while reading the body). The broker turns those into `[response_unreadable]` with the upstream status, like a reply it could not decode, and records the status on the timeline with the cause (`response_too_large`, `timeout`, `upstream_error`). A failure before any status line is unchanged (`[upstream_timeout]` etc.), since Forge cannot tell whether the request ran. Decision: `_http.send` keeps raising its own errors (with `upstream_status` attached) so the transport contract and its tests are unchanged; the broker does the conversion. docs/MCP_Usage.md and the tool description updated.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Cheaper idle work in the agent sweeper and call path

`expire_due` now reads the live grants' status and times first and opens `BEGIN IMMEDIATE` only when one is due (it re-reads inside the lock, so a grant decided in between is left alone); an idle sweep ends its read transaction and takes no write lock. `http_call` checks the Forge-wide and per-session call slots (the token's live session, read only) before `_plan_call`, so a call refused as `[busy]` neither queues for the write lock nor decrypts; `_call_slot` still checks again and claims once the plan names the session. The hourly timeline prune and the 30-day trash purge in the same sweeper loop are unchanged. Small refactor: `_status_at` holds the effective-status rule so the sweep can apply it to plain columns.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Cap concurrent grant-status waits per session

`forge_grant_status` with `wait_seconds` now claims one of 4 wait slots for its token (`MAX_WAITS_PER_SESSION`; a token has one live session and only its grants can be pending, so this is the per-session cap) before it subscribes to the event bus: an in-process counter like the call slot, claimed with no await between check and claim and released on return, timeout, error or cancellation. A fifth concurrent wait fails at once with `[too_many_waits]` (429) without subscribing, so an agent never holds more than 4 bus subscribers. A check without `wait_seconds` now only reads (it no longer subscribes) and is never limited. Decisions: 4 is the 3 pending requests a session can have plus one retry; a wait on an already-decided grant also takes a slot briefly (it returns at once), the price of bounding subscribers strictly. Documented in docs/MCP_Usage.md and the tool description.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Revoke grants when a secret's auth settings or value change

Saving agent access now revokes every approved grant of the secret when how the key is sent changes (`auth_style`, `auth_header`, `basic_role`, `basic_username`), and `update_secret` revokes them when the value actually changes (re-saving the same value doesn't). Both run in the same write transaction as the change and record `grant_revoked` on the timeline like the existing revocations. Decisions: rotation revokes (the user approved a specific key); pending requests are left pending for the user to decide under the new settings, because denying them would tell the agent not to ask again (`revoke_grants_for_secret(approved_only=True)`); a value the transport can't send still turns access off and denies pending requests as before. Security.md and threat-model T14 updated.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Tell the agent when a call was sent but its response couldn't be read

When the upstream answered but Forge can't decode the reply (unknown or stacked `Content-Encoding`, corrupt gzip/deflate/br, over 10 MiB decompressed), `forge_http_call` now fails with `[response_unreadable]`: the message says the request was sent, gives the upstream HTTP status and asks the agent to check whether it took effect before repeating it (`details`: `sent`, `upstream_status`, `cause`). The timeline keeps the specific cause (`unsupported_encoding`, `upstream_error`, `response_too_large`) as the outcome, with the status. The message is fixed Forge text plus the status code, and the error is raised outside the except block so no zlib/brotli exception rides along. Decision: one new code rather than rewording three, so an agent can branch on "sent".
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Timeline rows link to the item they mention

Agent Sessions timeline rows for notes and documents open the item while it exists, show an "In trash" badge that opens its Trash entry (highlighted) while it is trashed, and say "deleted" once it is gone; "Linked" rows name and open both linked items. The events API adds `ref_state` (`live`/`trashed`/`deleted`) and `link_items`, computed when the page is read, so a restore shows on the next load. Decisions: no new endpoint (the state rides on the existing events response, a few batched queries per page); project and prompt rows stay unlinked; an open timeline doesn't live-update an item's state.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

### Undo or trash for agent writes and deletes

Notes and documents a project-bound token deletes now go to a Trash instead of being deleted: migration 0014 adds `deleted_at` and `deleted_by_token_id` to `notes` and `documents` (and `ref_title` to `agent_events`), with a downgrade that purges trashed rows and drops the columns without copying the FTS tables. Trashed rows are hidden from every list, search, get, count, link list and tool, and a trashed id gives the same error as an unknown one. `/api/trash` lists them (with the deleting token's name), restores them with their tags and links, or deletes them forever; the hourly sweeper purges them after 30 days. A new Trash page (Library → Trash) shows them. Note/document create, update and delete timeline events record the item's title. Decisions: only bound-token deletes are trashed (browser and unbound deletes unchanged; follow-up added); tags and links are kept while trashed and hidden in link lists; retention is a fixed 30 days, not a setting; backups carry the trash state; no per-token rate limit (follow-up added). Also fixed: deleting a tagged note or document failed with a foreign-key error.
**Completed:** 2026-12-08 (branch claude/eloquent-euler-khs3ta)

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
