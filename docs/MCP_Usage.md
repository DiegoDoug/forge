# Using Forge from Claude / Claude Code

Forge's MCP server (off by default — see [Deployment.md](Deployment.md#mcp-server-for-claude--claude-code-optional)
for enabling it and provisioning a token) turns Forge into Claude's
persistent knowledge substrate: a place Claude can search, retrieve,
organize, and remember across conversations, scoped by a bearer token you
control.

## Tools at a glance

| Category | Tools | Scope |
|---|---|---|
| Retrieval | `forge_search`, `forge_context`, `forge_get_note`, `forge_get_document`, `forge_list_projects`, `forge_get_project` | `forge:read` |
| Notes/Documents/Projects CRUD | `forge_create/update_note`, `forge_create/update_document`, `forge_create/update_project` | `forge:write` |
| Deletion | `forge_delete_note`, `forge_delete_document` | `forge:delete` |
| Knowledge graph | `forge_link_items`, `forge_unlink_items` | `forge:write` |
| Memory | `forge_capture_decision`, `forge_capture_session` | `forge:write` |
| Agent session (project-bound tokens only) | `forge_start_session` | `forge:read` |
| Using a project secret (project-bound tokens only) | `forge_list_grantable_secrets`, `forge_request_secret`, `forge_grant_status`, `forge_http_call` | `forge:secrets` |

23 tools in all. An unbound token sees the 18 it always had; a
project-bound token sees 22 of them, limited to its project (below).

`forge_list_prompts` and `forge_get_prompt` were removed with Prompt Studio
(see `CHANGELOG.md`). For one release, calling either returns an error whose
message starts with `tool_removed:`, for any token.

Full contract for every tool (input/output/error shape) is
[`06_API.md`](../forge-docs/implementation/Phase-11-Claude-MCP/06_API.md).
Two resources are also exposed for orientation: `forge://projects` (list)
and `forge://projects/{id}` (detail) — a client that auto-discovers
resources gets a project overview without an explicit tool call.

## The core workflow: `forge_context` before you write

Before creating or changing anything, call `forge_context` with the topic
you're about to work on:

```
forge_context(topic="Phase 11 MCP auth")
```

This returns, in one call: the matching project (if `project_id` was
given), the Notes and Documents whose content matches the topic (with their
tags), and the links already drawn between them. It exists specifically so
you don't have to chain `forge_search` → `forge_get_note` → `forge_get_note`
→ ... to build the same picture — one call gives you the aggregate, and you
only reach for `forge_get_note`/`forge_get_document` afterward for the full
body of something `forge_context`'s summary told you is worth reading in
full.

Use `forge_search` instead of `forge_context` when you have a specific
query and don't need the aggregate framing (project + tags + links) —
e.g. "does a note about X already exist" before creating a duplicate.

## Persisting memory: `forge_capture_decision` / `forge_capture_session`

These exist so something you learn or decide in this conversation is still
there the next time a Claude session (this one or a different one) opens
Forge. Both are thin wrappers over `forge_create_note` — a captured item
*is* an ordinary Note, tagged `ai-decision` or `ai-session`, discoverable
through `forge_search`/`forge_context` exactly like anything a human wrote
in the Notes board. There is no separate memory store to fall out of sync
with the rest of Forge.

**When to use which:**

- `forge_capture_decision(summary, detail?, project_id?)` — an architectural
  or product decision worth remembering *why*, not just *what*. `summary`
  becomes the note's title (`Decision: <summary>`); put the reasoning in
  `detail`, not the summary — `forge_context`'s output shows summaries as
  snippets, so the reasoning is what a later session actually needs to see.
- `forge_capture_session(summary, detail?, project_id?)` — a summary of what
  this conversation accomplished, for a later session to pick up the
  thread. Title becomes `Session <YYYY-MM-DD>: <summary>`.

**Worked example** — a session that redesigns Forge's auth model, then a
later session that needs to know why:

```
# Session 1, after the redesign is agreed:
forge_capture_decision(
    summary: "MCP tokens use bearer auth, not OAuth",
    detail: "OAuth needs a standing authorization server, disproportionate "
            "for a single-tenant instance. Static, revocable bearer tokens "
            "fit the existing 'one operator, one master key' trust model. "
            "Revisit if multi-user support is ever added.",
    project_id: "<forge-project-id>",
)

# Session 2, days later, a different conversation:
forge_context(topic: "MCP auth", project_id: "<forge-project-id>")
# -> notes[] includes "Decision: MCP tokens use bearer auth, not OAuth",
#    tagged ai-decision, with the reasoning in its snippet/content.
```

`summary` is capped at 180 characters (leaves room for the prefix within
the Notes title limit) — put anything longer in `detail`.

## Using a project secret: ask, wait, call

A token created with a project (Settings → Claude / MCP access) binds Claude
to that project and opens an Agent Session the user can watch on the Agent
Sessions page. With `forge:secrets`, Claude can use, never read, a project
secret the user has turned on for agents:

```
forge_list_grantable_secrets()            # which secrets, which hosts
forge_request_secret(secret_id, method: "POST", host: "api.github.com",
                     reason: "Open an issue for the failing test",
                     methods: ["GET"])    # the user sees this on the approval card
forge_grant_status(grant_id, wait_seconds: 20)   # repeat while "pending"
forge_http_call(secret_id, method: "POST",
                url: "https://api.github.com/repos/o/r/issues", body: "...")
```

Forge attaches the key itself and redacts it from the response. A grant
covers one method on one host (any path) for the time the user picked; if
the user clicks "Deny & end session", calls fail with `[agent_paused]` until
they resume the agent. A session runs at most 4 `forge_http_call`s at once
(16 across Forge); more fail at once with `[busy]`. It also runs at most 4
`forge_grant_status` waits (`wait_seconds` above 0) at once; more fail with
`[too_many_waits]`. Rules and limits:
[Security.md](Security.md#agent-sessions-agents-using-a-secret-without-seeing-it).

## Project-bound tokens

A token created with a project works only inside it, through a fixed
allowlist that fails closed (a tool added later stays refused until it is
added to the list). A project-bound token gets every tool except
`forge_create_project`, each limited to its project:

| Tool | With a project-bound token |
|---|---|
| `forge_start_session`, secret tools | As above. |
| `forge_search`, `forge_context`, `forge_capture_decision`, `forge_capture_session` | Always the token's project; another `project_id` fails with `[wrong_project]`. |
| `forge_get_note`, `forge_get_document`, `forge_get_project` | Only items in the token's project. |
| `forge_create_note`, `forge_create_document` | Always created in the token's project; another `project_id` fails with `[wrong_project]`. |
| `forge_update_note`, `forge_update_document` | Only items in the token's project; a `project_id` other than the token's fails with `[wrong_project]` (no moving items out). |
| `forge_delete_note`, `forge_delete_document` | Only items in the token's project. Still needs `forge:delete` and `confirm: true`. The item goes to the Forge trash (see below), as every delete does. |
| `forge_link_items` | Both items must be in the token's project. Self-links stay refused (`[knowledge_link_self]`). |
| `forge_unlink_items` | The link must have at least one item left, and every item it still has must be in the token's project. |
| `forge_list_projects` | Returns only the token's project. |
| `forge_update_project` | Only the token's project, and only `name`, `description` and `color`. Any call that sets `archived` fails whole with `[bound_cannot_archive]`: ask the user to archive it in Forge. |

**"Not found" can mean "in another project".** A note, document, link or
project outside the token's project (an unscoped item included) gets exactly
the same `[not_found]` error as an id that doesn't exist, so the agent learns
nothing about the rest of Forge. If your agent says it can't find something
you can see, check which project the item is in. (Forge logs the hidden
lookup at DEBUG.)

Examples, with a token bound to project `p-alpha`:

```text
forge_create_note {"title": "Plan"}                          -> note in p-alpha
forge_create_note {"title": "Plan", "project_id": "p-beta"}   -> [wrong_project] This token is bound to one project; ...
forge_update_note {"note_id": "<beta note>", "title": "x"}    -> [not_found] Note not found
forge_update_note {"note_id": "<alpha note>", "project_id": "p-beta"} -> [wrong_project] ...
forge_delete_document {"document_id": "<alpha doc>", "confirm": true} (token without forge:delete)
  -> [forbidden] MCP token lacks required scope: forge:delete; ask the user for a token with this scope (Settings → Claude / MCP access)
forge_link_items {"source_type": "note", "source_id": "<alpha note>", "target_type": "note", "target_id": "<beta note>"}
  -> [not_found] Note not found
forge_unlink_items {"link_id": "<link to a beta item>"}       -> [not_found] Link not found
forge_list_projects {}                                        -> [p-alpha]
forge_update_project {"project_id": "p-alpha", "name": "Alpha", "archived": true}
  -> [bound_cannot_archive] Project-bound tokens can't archive their project; ask the user to archive it in Forge
```

**Deletes go to the trash.** A project-bound token with `forge:delete` can
delete any note or document in its project, including ones a person wrote.
The item is moved to the Forge trash instead of being deleted: it disappears
from every list, search and tool (a trashed id is "not found", exactly like
an unknown one), and the user can restore it, with its tags and links, from
the **Trash** page for 30 days, after which it is deleted for good. The
tool's reply is the same as before (`{"deleted": true, "id": ...}`). Grant
`forge:delete` to an agent's token only when it needs it. Deletes are also
rate limited per token (see "Deletion" below); a refused delete shows on the
timeline as `delete_refused`, once per minute.

**The timeline.** Every successful write by a project-bound token is
recorded on the session's timeline on the Agent Sessions page:
`note_created`, `note_updated`, `note_deleted`, `document_created`,
`document_updated`, `document_deleted`, `items_linked` (only when a new
link is made), `items_unlinked` and `project_updated`, alongside the
existing `memory_written` and `search` (sessions from before the
prompt tools were removed can also show `prompt_fetched`). Note and
document events record the item's title at the time (`ref_title`), so a row
reads "Deleted note “Release plan”". A row opens the item it mentions while
it exists, opens its Trash entry while it is in the trash, and says
"deleted" once it is gone; a link row names and opens both linked items. The timeline is best-effort: if recording
an event fails, the tool call still succeeds and Forge logs the lost event
at ERROR. Events older than the retention set in Settings (default
`FORGE_AGENT_EVENT_RETENTION_DAYS`, 90) are removed; see [Deployment.md](Deployment.md#agent-timeline-retention).

`tools/list` leaves out the one refused tool, which fails with
`[tool_not_allowed]`. The `forge://projects` resource is hidden and refused;
`forge://projects/{id}` answers only for the token's own project. An
unbound token calling a project-bound tool gets `[bound_token_required]`.
Unbound tokens behave as before: same arguments, same results and error codes,
no timeline events. The one change for every token is that a missing-scope
error now ends with a hint to ask the user for a token with that scope.

## Error codes

Every tool error, for any token, reads `Error executing tool <name>:
[<code>] <message>`, so Claude can branch on the code. The ones worth
handling: `[grant_required]`, `[grant_denied]` (don't ask again),
`[grant_expired]` (ask again if still needed), `[pending_limit]` (3 requests
already waiting), `[too_many_waits]` (4 `forge_grant_status` calls with
`wait_seconds` already running in this session; let one return, or check
without waiting), `[agent_paused]`, `[busy]` (4 `forge_http_call`s already
running in this session, or 16 across Forge), `[host_not_allowed]`,
`[not_grantable]`, `[destination_blocked]` (the host resolved to a private
address), `[upstream_timeout]`, `[upstream_error]`, `[response_too_large]`,
`[response_unreadable]` (the request **was sent** and the host answered,
but Forge couldn't read the reply: an unknown or corrupt content encoding, a
body over 10 MiB raw or decompressed, or a timeout or broken connection
after the status line arrived; the message gives the upstream HTTP status,
so check whether a POST/PUT/DELETE took effect before repeating it; the
session timeline shows the status and the specific cause, such as
`unsupported_encoding` or `timeout`), `[invalid_request]`,
`[delete_rate_limited]` (more than 10 deletes in a minute by this token;
nothing was deleted, the message says how many seconds to wait),
`[tool_not_allowed]`, `[bound_token_required]`, `[wrong_project]`,
`[bound_cannot_archive]`, `[forbidden]` (missing scope; the message says
which, and to ask the user for a token with it) and `[not_found]`. From
`forge_http_call`, `[upstream_timeout]`, `[upstream_error]` and
`[response_too_large]` mean no status line arrived, so Forge can't tell
whether the request ran.
Two kinds of failure carry no code: the
MCP SDK's own argument validation (a wrong or missing argument type) and
resource reads.

## What Claude cannot reach through this server

Secret values, Settings and Crypto are not exposed: no tool returns a
secret's value, and MCP code reaches the vault only through the Agent
Sessions broker above (enforced by a transitive import check in the backend
test suite, not just a documented convention). To read or change a secret,
use the Forge UI.

## Deletion

`forge_delete_note`/`forge_delete_document` require `confirm: true` as a
literal boolean in the structured tool call — never inferred from
conversation ("yes, delete it" in chat does not satisfy this). With any
token, bound or unbound, the item goes to the Forge trash, where the user can
restore it (with its tags and links) for 30 days before it is deleted for
good; until then it is "not found" to every tool. Only the user can empty
the trash, from the Trash page.

Each token, bound or unbound, can delete at most 10 notes or documents per
minute (a sliding window, counted per token, kept in memory so a restart
resets it). Past that, the delete is refused with `[delete_rate_limited]`,
nothing is deleted, and the message says how many seconds until the next
slot frees up. Deletes that fail for another reason (not found, no
`confirm: true`, missing scope) don't count. The limit is there so a steered
agent can't empty a project in one burst; for a project-bound token the
first refusal in each minute is also recorded on the timeline
(`delete_refused`, naming the item). Either way, to hide a note reversibly
instead, prefer `forge_update_note` with `archived: true` (documents have no
archive flag).
