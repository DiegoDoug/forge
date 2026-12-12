# API

Forge's backend is a documented REST API — interactive docs are always
available at **`/docs`** (Swagger UI) and **`/redoc`**, generated from the
FastAPI route definitions and Pydantic schemas, so this file is a map, not a
full reference.

## Conventions

- All endpoints except `/health`, `/version`, `/api/setup/*`, and
  `/api/auth/*` require a valid session cookie (see
  [Security.md](Security.md)).
- Request/response bodies are JSON except file uploads (`multipart/form-data`
  on `POST /api/ingest/jobs`) and file downloads.
- Errors always come back as:
  ```json
  { "error": { "code": "not_found", "message": "Secret not found", "details": null } }
  ```
  `code` is machine-readable (`not_found`, `unauthorized`, `setup_required`,
  `forbidden`, `conflict`, `validation_error`, `app_error`,
  `internal_error`, `http_error`, plus feature codes such as
  `already_decided` and `cross_site_request`); `message` is human-readable;
  `details` is present for validation errors (a list of Pydantic error
  objects) and for some feature errors (`already_decided` carries
  `{"current_status": ...}`).
- State-changing routes take JSON. The Agent Sessions routes that take no
  body also refuse a browser request whose `Sec-Fetch-Site` isn't
  `same-origin`, and need an `X-Forge-Request: 1` header (403
  `cross_site_request`, see [Security.md](Security.md)).
- List endpoints return arrays directly (not wrapped in `{data: [...]}`).
  Most have no pagination yet (see [Roadmap.md](Roadmap.md)). The exceptions:
  an Agent Sessions timeline (`/api/agent-sessions/{id}/events`) pages with
  `before`/`after` seq cursors and `limit` (max 50), and the sessions list
  takes `limit` (default 100, max 500); the latest session of each paused
  token is added even when `limit` cuts it, so the list can be longer than
  `limit`.

## Endpoint groups

| Prefix | Covers |
|---|---|
| `/health`, `/version`, `/system/status` | Unauthenticated health/version/storage info |
| `/api/setup`, `/api/auth` | First-run setup, unlock/lock, session check, password change |
| `/api/secrets` | Secrets, folders, tags, version history (`/api/vault` still resolves as a temporary compatibility alias, see [DecisionLog.md](DecisionLog.md)); `GET`/`PUT /api/secrets/secrets/{id}/agent-access` reads and sets a secret's agent access (allowed hosts, how the key is sent, recent agent use, and `unavailable_reason` when it can't be turned on); `POST /api/secrets/secrets/match` takes `{"items": [{"name", "value"}]}` (at most 500) and returns, per item, its `name`, the existing secret with that name (`secret_id`, or null) and `value_matches`, whether its stored value equals the given one. Values are compared on the server and never returned; the paste chip and the `.env` import use it before creating a secret |
| `/api/agent-sessions` | Agent Sessions: sessions (live first) and one session's grants, timeline (note/document events carry `ref_title`, the item's title when it happened, and `ref_state`, whether the item is `live`, `trashed` or `deleted` now; link events carry `ref_state` and, while the link exists, `link_items`, its two items with their titles and states) and project context (`/{id}/context`: grantable secrets and memories, the counts `forge_start_session` gives the agent) (`/{id}/events`, 50 per page, `before=<seq>` to page back, `after=<seq>` to catch up); the approval queue (`/pending-grants`) and decisions (`/grants/{id}/approve` with methods and 5/15/60 minutes, `/deny`, `/deny-and-end`, `/revoke`); `/{id}/end`; `/tokens/{id}/resume`; and `/stream`, one Server-Sent Events stream per browser (`ready`, `grant`, `event`, `session`, `token`, and a `ping` after 10s of silence). Messages carry ids and states only. The stream re-checks the browser session on each ping (and at least every 10s while events flow) and ends when it is no longer valid; locking Forge or changing the master password ends every open stream at once, and the browser reconnects. |
| `/api/generators` | Password/UUID/NanoID/random-bytes/API-key/JWT-secret generation, entropy estimate |
| `/api/crypto` | Base64, hashing, AES-256-GCM, JWT decode/verify/build, RSA, ECDSA |
| `/api/converters` | Cron expression parsing (other converters run client-side), plus a read-only `providers` listing of registered document-conversion providers |
| `/api/notes` | Note CRUD + full-text search; `DELETE` moves the note to the Trash (`/api/trash`) |
| `/api/documents` | Document CRUD, full-text search, and multi-format export (txt/md/doc/docx/pdf/xml); `DELETE` moves the document to the Trash |
| `/api/ingest` | Document upload → Markdown conversion jobs, preview, save-to-notes (reached via the File convert tool on the Tools page, `/tools/file-convert`; `/ingest` itself redirects there) |
| `/api/search` | Combined secrets + notes + documents search for the command palette |
| `/api/workbench` | Home's pinned tools and recent notes (the endpoint keeps its Workbench name): layout (panels + pinned tools), storage/recent-activity/recent-notes aggregation, layout update/reset. `recent_notes` holds the six most recently updated notes and documents, each with a `type` (`note` or `document`; a document's `color` is null). Pins are tool registry IDs plus the section pins `secrets`, `notes` and `tools`; older saved pin keys (including `documents`, which becomes `notes`) are mapped on read and write. `panels` is still accepted and returned, but Home does not show panels |
| `/api/settings` | Theme (`GET`/`PUT /api/settings/theme`; `PUT` takes 1-20 characters; the browser applies the saved theme after unlock, so the server's copy wins over the browser's own), backup export/import, about, and the Agent Sessions timeline retention: `GET /api/settings/agent-event-retention` returns `days` (in effect), `stored_days` (saved in Settings, or null), `default_days` (`FORGE_AGENT_EVENT_RETENTION_DAYS`) and `max_days` (36500); `PUT` with `{"days": n}` (a whole number, 0 to 36500; 0 keeps every event) saves it, `{"days": null}` goes back to the default, anything else is 422 `validation_error`. Browser session only; the `PUT` also needs `X-Forge-Request` or a JSON content type and refuses a cross-site `Sec-Fetch-Site` (403 `cross_site_request`). The hourly prune reads the value each run. Backups: `GET /api/settings/backup` exports `version` 2 with `folders`, `tags`, `secrets`, `notes` and `settings` (`theme`, `agent_event_retention_days`; never the password hash), plus `warnings` (what the export had to leave out, such as a saved theme over 20 characters, which the Settings page shows; ignored on import); `POST /api/settings/backup/import` takes version 1 (no `settings`; the current settings are left alone) or 2, applies only the `settings` keys present, and returns the counts plus `settings` (how many settings it restored). An unknown version or a bad setting (theme not 1-20 characters or null, retention outside 0-36500 or not a whole number) is 422 `validation_error` and nothing is replaced. |
| `/api/demo` | Demo data. `GET` returns `can_load` (true while there are no secrets and no live notes or documents) and `loaded`, the counts of items tagged `demo`; `POST /api/demo/load` adds three secrets, three notes and a document, all tagged `demo`, in one transaction (201 with the counts, or 409 `demo_not_empty`); `DELETE /api/demo` deletes every item tagged `demo` for good (not to the Trash), then the tag, and returns the counts. Browser session, CSRF guard as for `/api/trash` |
| `/api/trash` | Deleted notes and documents, from the browser or any MCP token: `GET /api/trash` (optional `project_id`, `limit` 1-200, default 50, and `offset`; one page, newest deletion first, each item with `deleted_at`, `purge_at`, and the deleting MCP token's id and name, both null for a browser delete, plus `total`, `next_offset` (null on the last page) and `retention_days`, 30), `POST /api/trash/{note\|document}/{id}/restore`, and `DELETE /api/trash/{note\|document}/{id}` ("Delete forever"). Items are purged 30 days after deletion, hourly, in batches of 50 so a restore never waits long; if another write still holds the lock past SQLite's busy timeout, restore and delete-forever answer 503 `trash_busy` (try again). Restore and delete-forever take no body, so like Agent Sessions' body-less posts they need `X-Forge-Request` (the CSRF guard). A trashed item is 404 on every `/api/notes`, `/api/documents` and `/api/knowledge` route. |
| `/api/model-playground` | Provider listing, per-provider API-key credentials (OpenAI, Anthropic, DeepSeek, Kimi, GLM, Gemini, Custom OpenAI-compatible), a stateless provider connection test, and prompt-comparison runs/history — see [Security.md](Security.md) "Outbound network calls" |
| `/api/projects` | Project CRUD (workspaces that Secrets/Notes/Documents optionally scope into via `project_id`), a per-project default AI provider/model, and a project-scoped AI quick-run that delegates to `/api/model-playground`'s run pipeline — no separate credential storage |
| `/api/knowledge` | Unified query over Notes + Documents (reuses `/api/notes` and `/api/documents`'s existing FTS5 search — no new index, per ADR-0015), AND-only tag filtering, a fixed 100-item result cap (`total`/`truncated`, no page/offset/limit parameter anywhere), tag assignment (shared `tags` table), and explicit note/document links visible from both sides. Does not touch `/api/search` or `/api/notes`, `/api/documents` themselves. |
| `/api/mcp/tokens` | Provisions/lists/revokes persistent MCP bearer tokens (never the tokens themselves as a resource Claude can read) — see [Security.md](Security.md#mcp-access-phase-11-off-by-default), or manage them from Settings → Claude / MCP access in the UI. All three need the browser session, except that the bootstrap token (`FORGE_MCP_BOOTSTRAP_TOKEN`) may `POST` the first, unbound token while none exists; after that it gets 403 `bootstrap_closed`, and on `GET`/`DELETE` 403 `forbidden`. A token created with `project_id` is project-bound (Agent Sessions); `paused_at` is set while "Deny & end session" has paused it. Not part of the MCP surface itself; the MCP transport lives at `/mcp` (a Streamable HTTP endpoint, not a REST resource — 23 tools + 2 resources, of which an unbound token sees 18 tools and a project-bound token 22, limited to its project, see [MCP_Usage.md](MCP_Usage.md#project-bound-tokens); see [`../forge-docs/implementation/Phase-11-Claude-MCP/06_API.md`](../forge-docs/implementation/Phase-11-Claude-MCP/06_API.md) for the full contract, or [MCP_Usage.md](MCP_Usage.md) for usage). Off by default (`FORGE_MCP_ENABLED`). |

## Example

```bash
# Unlock (stores the session cookie in cookies.txt)
curl -c cookies.txt -X POST http://localhost:8585/api/auth/unlock \
  -H "Content-Type: application/json" \
  -d '{"master_password": "..."}'

# Generate a password
curl -b cookies.txt -X POST http://localhost:8585/api/generators/password \
  -H "Content-Type: application/json" \
  -d '{"length": 24}'
```

## Why no versioned API path (`/api/v1/...`)

Forge's frontend and backend are always deployed together as one unit —
there's no independent third-party API consumer to protect from breaking
changes. If that changes, versioning gets added at that point rather than
speculatively.
