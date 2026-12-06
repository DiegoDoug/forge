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
| Prompt Studio (project-bound tokens only) | `forge_list_prompts`, `forge_get_prompt` | `forge:read` |
| Using a project secret (project-bound tokens only) | `forge_list_grantable_secrets`, `forge_request_secret`, `forge_grant_status`, `forge_http_call` | `forge:secrets` |

25 tools in all. An unbound token sees the 18 it always had; a
project-bound token sees a different set (below).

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
(16 across Forge); more fail at once with `[busy]`. Rules and limits:
[Security.md](Security.md#agent-sessions-agents-using-a-secret-without-seeing-it).

## Project-bound tokens

A token created with a project works only inside it, through a fixed
allowlist that fails closed (a tool added later stays refused until it is
added to the list):

- `forge_start_session`, the prompt tools and, with `forge:secrets`, the
  four secret tools above;
- `forge_search`, `forge_context`, `forge_get_note`, `forge_get_document`,
  `forge_get_project`, `forge_capture_decision` and `forge_capture_session`,
  limited to the token's project.

Every other tool fails with `[tool_not_allowed]`, and `tools/list` leaves it
out. The `forge://projects` resource is hidden and refused;
`forge://projects/{id}` answers only for the token's own project. An
unbound token calling a project-bound tool gets `[bound_token_required]`.

## Error codes

Every tool error, for any token, reads `Error executing tool <name>:
[<code>] <message>`, so Claude can branch on the code. The ones worth
handling: `[grant_required]`, `[grant_denied]` (don't ask again),
`[grant_expired]` (ask again if still needed), `[pending_limit]` (3 requests
already waiting), `[agent_paused]`, `[busy]`, `[host_not_allowed]`,
`[not_grantable]`, `[destination_blocked]` (the host resolved to a private
address), `[upstream_timeout]`, `[upstream_error]`, `[response_too_large]`,
`[unsupported_encoding]`, `[invalid_request]`, `[tool_not_allowed]`,
`[bound_token_required]`, `[forbidden]` (missing scope) and `[not_found]`.
Two kinds of failure carry no code: the
MCP SDK's own argument validation (a wrong or missing argument type) and
resource reads.

## What Claude cannot reach through this server

Secret values, Settings and Crypto are not exposed: no tool returns a
secret's value, and MCP code reaches the vault only through the Agent
Sessions broker above (enforced by a transitive import check in the backend
test suite, not just a documented convention). To read or change a secret,
use the Forge UI.

## Deletion is permanent

`forge_delete_note`/`forge_delete_document` require `confirm: true` as a
literal boolean in the structured tool call — never inferred from
conversation ("yes, delete it" in chat does not satisfy this). There is no
trash; a deleted item is gone. Prefer `forge_update_note`/
`forge_update_document` with `archived: true` if you want to hide something
reversibly instead.
