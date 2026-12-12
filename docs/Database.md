# Database

SQLite, accessed async via `aiosqlite` at runtime and synchronously via
plain `sqlite3` for Alembic migrations (see `alembic/env.py` — this split
avoids nesting an event loop inside uvicorn's already-running one when
migrations run from the FastAPI lifespan on startup).

## Schema

| Table | Purpose |
|---|---|
| `app_config` | Single row (`id=1`): master password hash, theme (the last choice from any browser; it wins over a browser's localStorage copy, which only paints the page until the server answers), setup timestamp, and `agent_event_retention_days` (`0015_agent_event_retention_setting.py`; nullable: the timeline retention saved in Settings, NULL = use `FORGE_AGENT_EVENT_RETENTION_DAYS`) |
| `folders` | Secrets folders (self-referential `parent_id` for nesting) |
| `tags` | Secrets tags (name + color) |
| `secrets` | Secrets entries — `encrypted_value`/`encrypted_metadata` are PyNaCl ciphertext, never plaintext. The Agent access settings (`agent_enabled`, `agent_allowed_hosts` as a JSON list, `agent_auth_style`, `agent_auth_header`, `agent_basic_role`, `agent_basic_username`; `0012_agent_sessions.py`) are plain columns, off by default |
| `secret_versions` | Immutable snapshots written whenever a secret's value changes |
| `secret_tag_links` | Many-to-many join between `secrets` and `tags` |
| `notes` | Sticky notes — position/size/color/pin/archive + Markdown content. `deleted_at` (indexed) and `deleted_by_token_id` (no foreign key) mark a deleted note, now in the trash (`0014_trash.py`; the token id is null for a browser delete); every read path treats such a row as missing until it is restored or purged (see "Trash" below) |
| `notes_fts` | FTS5 virtual table over `notes.title`/`notes.content`, kept in sync by triggers |
| `documents` | Documents tab entries — title/pin + editor HTML content, stored as plain text (see [API.md](API.md) for export formats). Same `deleted_at`/`deleted_by_token_id` trash columns as `notes` (0014) |
| `documents_fts` | FTS5 virtual table over `documents.title`/`documents.content`, kept in sync by triggers |
| `activity_log` | Lightweight activity feed, returned by `/api/workbench` as `recent_activity` (the Workbench's "Recent Activity" panel showed it; Home has no such panel since M1) — never stores secret values or document contents. `source` column (Phase 11, additive, default `"ui"`) distinguishes MCP-originated writes (`"mcp"`) from browser-originated ones; unused by any write path until Milestone 2 registers the first MCP write tools. |
| `workbench_layout` | Single row (`id=1`): JSON-encoded `pinned_tools` (pin order of Home's pinned tools: tool registry IDs and the section pins `secrets`/`notes`/`tools`; older keys, including `documents` (now `notes`), are mapped on read and write) and `panels` (the retired Workbench grid's order/visibility, still stored and returned, not shown) |
| `projects` | Project workspaces (Phase 06) — name/description/color/archived plus an optional `default_provider`/`default_model` string pair referencing Model Playground's provider registry, never a credential |
| `note_tag_links` | Many-to-many join between `notes` and the existing `tags` table (Phase 07 Knowledge Hub) — mirrors `secret_tag_links` exactly, same shared tag vocabulary |
| `document_tag_links` | Many-to-many join between `documents` and `tags` (Phase 07) |
| `knowledge_links` | Explicit link between two knowledge items — `(source_type, source_id, target_type, target_id)`, `type` is `note` or `document` (Phase 07). Polymorphic, so there is no foreign key on `source_id`/`target_id`; SQLite cannot express a conditional FK across two possible target tables. Orphan prevention on delete is therefore application-enforced (`services/knowledge/service.py::purge_links_for`, invoked from `services/trash/service.py` when a trashed item is purged or deleted forever, and from `services/demo.py` when demo data is removed), not a database guarantee — the one place in this schema that trade-off is made. A pair is normalized before insert (ordered by `(type, id)`) so A→B and B→A always store as one row, enforced by a unique constraint on the four columns. |
| `mcp_tokens` | Individually-revocable MCP bearer credentials (Phase 11, `0010_mcp_tokens.py`) — `token_hash` only (HMAC-SHA256 keyed on `FORGE_MASTER_KEY`, never the plaintext), `scopes` (comma-separated), `revoked_at` (soft-revoke, row kept for audit history). No foreign keys — a standalone credential table, same independence as `app_config`. `0012_agent_sessions.py` adds `project_id` (set = project-bound token; indexed, deliberately not a foreign key, so deleting the project revokes the token but keeps its binding) and `paused_at` (set by "Deny & end session", cleared by "Resume agent"). |
| `agent_sessions` | Agent Sessions (`0012_agent_sessions.py`): one row per session of a project-bound token — `project_id` (not a foreign key, so sessions outlive their project as history), `mcp_token_id`, the client's self-reported `client_name`, `started_at`/`last_seen_at`/`ended_at`/`revoked_at`. A partial unique index on `mcp_token_id WHERE ended_at IS NULL` allows one live session per token. |
| `secret_grants` | A session's request to use one secret for one HTTP method on one host: `status` (`pending`/`approved`/`denied`/`expired`/`revoked`), the agent-written `reason`, extra `requested_methods`, `requested_at`/`decided_at`/`expires_at` (0012). Deleted with their secret (`ON DELETE CASCADE`). |
| `agent_events` | The session timeline (0012): one row per action, ordered by a globally unique, commit-ordered `seq` (never by `created_at`). `http_call` rows carry method, host, path without the query string, status, duration and outcome; never headers, bodies or secret values. `grant_id`/`secret_id`/`ref_type`/`ref_id` are loose references (no foreign keys), so the timeline outlives what it mentions. Rows older than the retention (`app_config.agent_event_retention_days` when set, else `FORGE_AGENT_EVENT_RETENTION_DAYS`, default 90; read on every run) are pruned hourly, never the highest-`seq` row; `0013_agent_events_created_at.py` indexes `created_at` for that prune. `ref_title` (0014) holds a note/document title as it was when the event was written. |

`secrets`, `notes`, `documents`, and `playground_runs` each additionally carry a nullable, indexed `project_id` foreign key to `projects.id` (added in `0008_projects.py`, see [ADR-0014](../forge-docs/decisions/0014-project-data-model-shape.md)) — an entity's project assignment is optional and additive; deleting a project clears `project_id` on everything that referenced it rather than deleting those rows.

Every table uses a `TEXT` primary key (a 32-char hex UUID from
`models/base.py::new_id`), not an auto-increment integer — this makes IDs
safe to expose in URLs/exports without leaking row counts, and makes backup
import (`services/settings/backup.py`) trivial (IDs round-trip exactly).

## Trash

A deleted note or document is not deleted at once, whoever deletes it (the
browser's `DELETE /api/notes|documents/{id}`, or any MCP token, bound or
unbound): `deleted_at` is set, `deleted_by_token_id` names the MCP token
(null for the browser), and the row stays, with its tag assignments and
`knowledge_links` rows. List, search (the FTS queries filter
`deleted_at IS NULL` before their `LIMIT`), get, update, link, tag, project
counts and the Workbench all skip it; link lists hide a link whose other end
is trashed. `services/trash/service.py` is the only code that reads trashed
rows: `GET /api/trash`, restore (clears both columns), "Delete forever", and
`purge_expired`, which the Agent Sessions sweeper runs hourly to delete rows
trashed more than 30 days ago (`TRASH_RETENTION_DAYS`), 50 items per short
write transaction with a pause between them, so a restore waiting for the
lock gets it. A purge deletes the item's links and tag assignments with the
row. Nothing else deletes a note
or document row, except the Settings backup import, which replaces every
note (a whole-database restore the UI confirms first; documents aren't in
backups), and Remove demo data (`DELETE /api/demo`, `services/demo.py`),
which deletes every secret, note and document tagged `demo`, trashed ones
included, with their links and tag assignments, then the tag, without going
through the Trash.

Backups (`services/settings/backup.py`) carry a trashed note's `deleted_at`
and `deleted_by_token_id`, so it is still in the trash after a restore.

Backup version 2 adds a `settings` object with two `app_config` columns,
`theme` and `agent_event_retention_days` (null = the env default). The
master password hash and the setup/creation timestamps are never exported.
An import applies only the keys the bundle has, in the same transaction as
the rest of the restore; a version 1 bundle has no `settings` and leaves
`app_config` unchanged.
Downgrading past 0014 deletes trashed rows (with their links and tags)
before dropping the columns, and drops them with SQLite's native
`ALTER TABLE ... DROP COLUMN` so the FTS triggers and rowids stay intact.

## Full-text search

`notes_fts` is an **external-content FTS5 table** (`content='notes',
content_rowid='rowid'`) — it stores no data of its own, just an index that
joins back to `notes` via SQLite's implicit `rowid`. Three triggers
(`notes_ai`/`notes_ad`/`notes_au`, created in the initial migration) keep it
in sync automatically; application code never has to remember to update the
index. `documents_fts` (added in `0002_documents.py`) follows the identical
pattern over `documents`.

Secrets are **not** in an FTS index — only `secrets.name` is
searchable (plain `LIKE`), and only the name; values stay encrypted and are
never indexed in plaintext.

The Knowledge Hub (`/api/knowledge`, Phase 07) reuses these same two indexes
via the existing `notes_service.search_notes()`/`documents_service.search_documents()`
functions rather than introducing a third index or its own `MATCH` SQL — see
[ADR-0015](../forge-docs/decisions/0015-knowledge-hub-reuses-fts5.md).

## Migrations

Alembic-managed, in `backend/alembic/versions/`. The initial migration
(`0001_initial_schema.py`) builds every table from `SQLModel.metadata`
directly rather than hand-written `op.create_table()` calls — the models in
`app/models/` are the single source of truth for the starting schema, plus
the raw FTS5 DDL and triggers that SQLModel can't express.

**Every migration after that should be a normal, explicit Alembic revision**
(autogenerated via `alembic revision --autogenerate -m "..."` and reviewed,
or hand-written for anything SQLite's limited `ALTER TABLE` support can't
autogenerate — index/FTS/trigger changes, mostly). `render_as_batch=True` is
set in `alembic/env.py` so column-level changes use SQLite's
create-table-copy-drop dance under the hood automatically.

Migrations run automatically on backend startup
(`app/main.py::_run_migrations`) — there's no separate migration step in
deployment.

## Why SQLite, not Postgres

Forge targets self-hosting on modest hardware (a Raspberry Pi, a $5 VPS) by
a single user or small team. SQLite with FTS5 covers the search
requirements, WAL mode handles the concurrency Forge actually needs (a
handful of requests from one browser session), and it removes an entire
service (plus its backup/upgrade/connection-pool concerns) from the deploy.
If Forge ever needs multi-writer concurrency at real scale, that's a
deliberate future migration, not a default to hedge against now.
