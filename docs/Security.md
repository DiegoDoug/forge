# Security

## Threat model

Forge assumes:

- A single trusted operator/user per instance (no multi-tenancy, no RBAC).
- The primary risk is **database or backup theft** — someone getting a copy
  of `forge.db` or a JSON backup export without also having
  `FORGE_MASTER_KEY`.
- The secondary risk is **unauthorized network access** to a running
  instance (someone on the same LAN, or the internet if misconfigured).

It does **not** defend against a compromised host (root access, memory
dumps) or a malicious operator — at that point the master key and an
unlocked session are both available in-process anyway.

## Encryption at rest

Secret values and metadata are encrypted with **PyNaCl's SecretBox**
(XSalsa20-Poly1305, authenticated) before they're written to SQLite. The key
is derived from `FORGE_MASTER_KEY` via BLAKE2b (`app/core/security.py`) —
any string works, but a high-entropy random value
(`openssl rand -base64 32`) is what you should actually use.

The key **never touches the database**. It lives only in the backend
process's environment. This is the whole point: a stolen `forge.db` file (or
a stolen JSON backup export) is ciphertext without it.

`SecretVersion` rows (edit history) are encrypted the same way — old values
aren't recoverable without the same key, and deleting a secret's versions
happens via normal cascade delete, not a separate "purge" step.

## Authentication

Single-user, password-gated:

1. First run: **Settings-free setup flow** (`/setup`) hashes a
   user-chosen master password with **Argon2id** (via `nacl.pwhash`) and
   stores only the hash (`AppConfig.master_password_hash`).
2. Unlocking (`/unlock`) verifies the password against that hash and issues
   a session token: `"<expiry>.<hmac>"`, HMAC-SHA256-signed with a key
   derived from `FORGE_MASTER_KEY` + the current password hash
   (`issue_session_token` / `verify_session_token`).
3. The token is set as an **httpOnly, SameSite=Lax** cookie. It's stateless
   — there's no server-side session table — so changing the master password
   invalidates every existing session for free (the HMAC key changes).

Every API route except `/health`, `/version`, `/api/setup/*`, and
`/api/auth/*` requires a valid session (`AuthDep` in `app/api/deps.py`).

### Why not just rely on `FORGE_MASTER_KEY` for login?

Because it's meant to be a long-lived infrastructure secret (set once in
`.env`, rarely typed), not something you enter to unlock the UI daily. The
master password is the day-to-day credential; `FORGE_MASTER_KEY` is what
makes stolen data useless without it.

## MCP access (Phase 11, off by default)

A second, independent auth scheme for Claude/Claude Code — never a replacement for, or a way to derive, the browser session above. See [ADR-0019](../forge-docs/decisions/0019-mcp-bearer-token-authentication.md) and [`../forge-docs/implementation/Phase-11-Claude-MCP/`](../forge-docs/implementation/Phase-11-Claude-MCP/) for the full design.

- Disabled unless `FORGE_MCP_ENABLED=true`. Disabled instances mount no `/mcp` route at all — no new attack surface by default.
- **Bootstrap token** (`FORGE_MCP_BOOTSTRAP_TOKEN`/`_FILE`) creates the first MCP token and nothing else, so a headless first run (a script, before anyone has unlocked the UI) can provision Claude's token. It is never accepted by `/mcp` itself. Its limits: it creates unbound tokens only (a project-bound token, and with it `forge:secrets`, needs a signed-in browser session: 403 `forbidden`), so it can never reach agent secrets; once any token exists, revoked ones included, it can't create another (403 `bootstrap_closed`, pointing to Settings → Claude / MCP access), so whoever finds it later can't mint an unbound token that Deny & end session wouldn't pause; and it can't list or revoke tokens (403 `forbidden`), which need the browser session. Still keep it out of agents' environments, and set `FORGE_MCP_BOOTSTRAP_ENABLED=false` once you've provisioned your first token; that closes the route to it entirely.
- **Persistent tokens** (`mcp_tokens` table) are what Claude actually connects with: individually issued, scoped (`forge:read`/`forge:write`/`forge:delete`/`forge:secrets`; `forge:secrets` is accepted only on a project-bound token, see "Agent Sessions" below), hashed at rest (HMAC-SHA256 keyed on `FORGE_MASTER_KEY`, never the plaintext), shown exactly once at creation, and individually revocable without touching the master password or any browser session. Manage tokens (issue/list/revoke) from **Settings → Claude / MCP access** in the UI, or via `POST/GET/DELETE /api/mcp/tokens` directly with your browser session cookie (no separate credential to manage them; the bootstrap token only ever creates the first one).
- **The vault is reachable from MCP only through the Agent Sessions broker** (`app/services/agent_sessions/`). No other code an MCP client can reach imports the vault key (`get_vault_crypto`/`VaultCrypto`), the Model Playground credential store, or `app/services/secrets/`, and only the broker calls `decrypt_for_broker`. `app/mcp/**` itself never imports the secrets, crypto or settings services. This is enforced by `tests/test_mcp_tools_static_checks.py`, which builds an import graph of `app/` (function-level imports included) and walks it transitively from every module under `app/mcp`, not just a documented convention. A second pass over every module in `app/` checks that only the broker imports its private modules (`_http`, `_scrub`, `_events`, `_hosts`), that nothing outside the broker and the secrets service names `decrypt_for_broker` (as an import or an attribute), and that the broker takes nothing else from the secrets service.
- Every MCP-originated create/delete mutation is recorded in the same `ActivityLog` the UI uses, distinguished only by a `source="mcp"` column — no parallel audit mechanism. A small number of documented exceptions (Note/Document updates, knowledge-graph link create/delete) produce no `ActivityLog` row, matching pre-existing REST behavior exactly rather than introducing new logging as a side effect — see [`MCP_Usage.md`](MCP_Usage.md) and the phase's own `08_ACCEPTANCE.md` for the full list.
- `forge://projects` (a static MCP resource — project name/description/color/counts, no secrets) is readable by any valid, non-revoked MCP token regardless of its granted scopes, a documented SDK limitation (no per-request scope check is possible for this one resource shape) — see `06_API.md` §5 in the phase's planning docs for detail. `forge://projects/{id}` and every tool enforce scope normally.

## Agent Sessions: agents using a secret without seeing it

A project-bound MCP token (created with a project in **Settings → Claude / MCP access**) lets an agent work inside that one project. With `forge:secrets`, the agent can ask to *use* one of that project's secrets in an HTTPS call that Forge makes for it (`forge_http_call`). The rules, all enforced in `app/services/agent_sessions/`:

- **Off by default, per secret.** The user turns on "Agent access" for a secret in its detail sheet and lists its allowed hosts and how the key is sent (Bearer, a named header, or HTTP Basic). Only secrets that belong to a project and are at least 16 characters long qualify, so short values can't be guessed back out of redacted responses. A backup carries each secret's agent access settings but not its project, so a restore brings them back turned off.
- **Every use is approved by the user, in the browser.** The agent's request (secret, method, host, and an agent-written reason shown as unverified) appears on the approval card. A grant covers one session, one secret, one HTTP method and one host (any path) for 5, 15 or 60 minutes. Pending requests lapse after 5 minutes, and a session can have at most 3 waiting. Approve and deny are browser-session routes only: MCP and bootstrap tokens can't decide grants.
- **The brake.** "Deny & end session" on the card denies the request, ends the session, revokes its grants and pauses the token: the agent's calls fail with `agent_paused` until the user clicks "Resume agent". "End session" and "Revoke token" are on the session page; revoking a token, deleting its project, turning agent access off or removing a host revokes the affected grants in the same transaction. A grant approves sending one key in one form, so rotating the secret's value or changing how it is sent (auth style, header name, basic role or username) revokes its approved grants in the same transaction too; pending requests stay on the card for the user to decide under the new settings.
- **Where the value can go.** Only `https://`, only port 443, only a host on that secret's allowed list, never an IP literal or a URL with a username. Forge resolves the name once, refuses the call unless every address is public (no private, loopback, link-local or other special ranges), connects to the checked address with SNI and certificate checks against the hostname, ignores proxy environment variables and doesn't follow redirects. Forge sets `Host`, `Accept-Encoding` and the auth header itself, and refuses agent-supplied hop-by-hop, `Proxy-*`, `Forwarded`/`X-Forwarded-*` headers and the header the secret is sent in.
- **What comes back.** `Authorization`, `Set-Cookie` and similar headers are dropped. The body is decompressed (gzip, deflate, br; unknown encodings fail) and every form of the value Forge can predict (raw, base64 standard and URL-safe with and without padding, percent-encoded as Python and JavaScript encode it, escaped inside a JSON string (with or without `\/`), hex, and the Basic `user:password` pair) is replaced with `[REDACTED:<secret id>]` before the 1 MiB return cap. Raw responses over 10 MiB are refused. Calls time out after 10s to connect and 30s overall.
- **No leaks through errors or logs.** The transport never logs, silences its HTTP libraries during a call, and raises only Forge errors whose messages carry no library text, header values or query strings. The database connection is not held during the network call.
- **Everything is on the timeline.** Each session's requests, decisions and calls (method, host, path, status, duration; never headers or bodies) are recorded and shown live on the Agent Sessions page, as are its note, document, link and project changes (kind of change, item id, and for notes and documents the item's title at the time). The timeline is a record, not an audit log: an event that fails to record is logged at ERROR while the change itself stands, and events older than the retention set in Settings (default `FORGE_AGENT_EVENT_RETENTION_DAYS`, 90) are deleted.
- **Writes stay in the project.** A project-bound token can create, edit, delete and link notes and documents only in its own project, and edit only its own project's name, description and color; it can't archive the project, create projects or move items out. Items elsewhere answer "not found", exactly like an unknown id. A token with `forge:delete` can delete any note or document in its project, including ones you wrote. Those deletes go to the **Trash** (Library → Trash), like every other delete in Forge (yours and unbound tokens' too; the one exception is **Remove demo data**, below): the item is hidden everywhere, including from the agent, and you can restore it with its tags and links for 30 days before it is purged. A deleted note's content therefore stays in the database (and in Settings backups) until then; use **Delete forever** in the Trash to remove something at once. Each MCP token can also delete at most 10 notes or documents a minute (`[delete_rate_limited]` past that; the timeline shows the refusal), so a steered agent can't empty a project in one burst. Grant `forge:delete` to an agent only when it needs it. Delete, edit and create rows on the session timeline name the item's title; the title is whatever the note or document is called, which an agent may have written. Bound tokens issued before this change keep their scopes and gain these tools on upgrade (see [Deployment.md](Deployment.md#updating)).

What this does **not** promise: an agent with a grant can do anything that key can do on that host, with that method, until the grant ends, and an API that creates new credentials will hand them back unredacted. See [threat-model.md](threat-model.md) T14–T18 and the warning in the Agent access form.

## Demo data and pasted secrets

- **Remove demo data deletes for good.** `DELETE /api/demo` (Settings → Demo data, after a confirm step) permanently deletes every secret, note and document tagged `demo`, trashed ones included, and then the tag; it does not go through the Trash. It revokes agent grants on the secrets it deletes. An item you tagged `demo` yourself is deleted with the rest, so don't use that tag for your own data. The whole `/api/demo` router needs a browser session and the same-origin guard (`SameOriginDep`).
- **Value checks never reveal a value.** When a pasted secret or a `.env` import is about to be saved, the browser sends the names and values to `POST /api/secrets/secrets/match`. The server decrypts each stored secret with the same name, compares, and answers only the matching secret's id and whether the value is the same, so the browser never needs a reveal. Unlike a reveal, this check writes no activity entry. It needs a browser session, accepts at most 500 items per request, and has no rate limit, so anyone holding a session could confirm guesses of a named secret's value; a session can already reveal values outright, so this adds no new access. See [threat-model.md](threat-model.md) T12.

## Transport security

Forge doesn't terminate TLS itself — see [Deployment.md](Deployment.md).
`FORGE_SESSION_COOKIE_SECURE` defaults to `false` so plain-HTTP LAN
deployments aren't silently broken (a `Secure` cookie is dropped by browsers
on non-HTTPS origins); set it to `true` once you're behind TLS.

## Input handling

- All request bodies are validated through Pydantic schemas — nothing
  reaches a service function unvalidated.
- Uploaded filenames (Ingest) are sanitized (`_safe_name` in
  `app/api/routes/ingest.py`): directory components stripped, unsafe
  characters replaced, length-capped.
- File uploads are size- and count-capped (`FORGE_MAX_UPLOAD_FILE_SIZE_MB`,
  `FORGE_MAX_UPLOAD_BATCH_FILES` via `app/core/config.py`).
- Errors never leak stack traces or internals to the client — the global
  exception handler (`app/core/errors.py`) logs the full exception
  server-side and returns a generic `internal_error` envelope.

## Outbound network calls

Forge is self-hosted-first (see [`../forge-docs/01_PRODUCT_PRINCIPLES.md`](../forge-docs/01_PRODUCT_PRINCIPLES.md) §1.2) — every feature must work with zero internet access, and any feature that calls out to a third-party service must be opt-in and degrade to "disabled," never to a broken app.

Three features make outbound calls: two to third-party LLM providers, and the Agent Sessions broker to hosts the user allowed for a secret:

- **Ingest's optional vision-LLM path** (`app/services/ingest/vision.py`). A single API key, configured once via `FORGE_VISION_API_KEY` (an environment variable, never touched by the UI or stored in the database). Disabled unless both `FORGE_VISION_ENABLED=1` and a key are set. What leaves the instance: image bytes / PDF page renders and a fixed transcription prompt, sent to whatever `base_url` is configured (OpenAI by default, or any OpenAI-compatible endpoint).
- **Model Playground** (`app/services/model_playground/`, see [`../forge-docs/implementation/Phase-05-Model-Playground/`](../forge-docs/implementation/Phase-05-Model-Playground/)). Unlike Ingest's vision path, this feature is UI-configurable: a user adds a per-provider API key in Settings → AI providers (the Model Playground page itself was removed in the front-door revamp, M1), no redeploy required. Providers: OpenAI, Anthropic, DeepSeek, Kimi (Moonshot), GLM (Zhipu), Gemini, and a user-configurable "Custom (OpenAI-compatible)" endpoint (ADR-0012, extended by [ADR-0013](../forge-docs/decisions/0013-model-playground-deepseek-and-openai-compatible-providers.md)). What leaves the instance: the prompt text the user submits, sent to whichever provider(s)/model(s) they selected for that run (plus a fixed one-word test prompt for the connection-test endpoint, §"Connection test" below).
- **Projects' AI quick-run** (`app/services/projects/ai.py::run_project_prompt`, Phase 06, see [ADR-0014](../forge-docs/decisions/0014-project-data-model-shape.md)) is not a third outbound-call implementation — it stores a project's default provider/model as plain strings (never a credential) and calls Model Playground's own `runs.create_run()` directly for the actual network call. Same credential lookup, same adapters, same timeout/error handling as above; Projects adds zero new outbound-call code paths.

- **Agent Sessions call-through** (`app/services/agent_sessions/`, see "Agent Sessions" above). What leaves the instance: the agent's request (method, URL, headers, body) plus one secret's value in the auth header, only to that secret's allowed hosts, only under an approved, unexpired grant.

Rules that apply to all of them, and to any future outbound-call feature:

- **Never sent, regardless of feature:** `FORGE_MASTER_KEY`, the master password or its hash, or one provider's API key when calling a different provider.
- **A Secrets/Vault value leaves the process only through the Agent Sessions broker:** only that secret's value, only to one of its `agent_allowed_hosts`, only in the auth header the user chose, and only while an approved, unexpired grant covers that session, method and host. No other feature sends a vault value anywhere.
- **Opt-in, not on-by-default:** with no key configured, the feature is simply absent/disabled — the rest of the app functions normally (per [`../forge-docs/01_PRODUCT_PRINCIPLES.md`](../forge-docs/01_PRODUCT_PRINCIPLES.md) §1.2).
- **Credential storage:** provider API keys are encrypted at rest with the same `VaultCrypto` primitive (`app/core/security.py`) Secrets uses, decrypted only in-memory at the moment of the outbound call, and never echoed back by any API response after creation (write-only, like a password field) — see [ADR-0011](../forge-docs/decisions/0011-model-playground-provider-credential-security.md) for the full design rationale. This does not extend to a credential's `base_url` (Custom provider only) — that's an endpoint address, not a secret, and is safely echoed back so the UI can show what's configured.
- **Failure isolation:** every outbound call has a hard timeout (60s for a run, 20s for a connection test) and a provider failure/timeout produces a user-legible, per-call error — never a stack trace, and never one provider's failure blocking or corrupting another's result in the same operation.

### Connection test

`POST /api/model-playground/providers/test-connection` lets a user validate a provider/API key/base URL/model combination before saving it. It's stateless: the request body carries a not-yet-saved API key (and, for the Custom provider, a not-yet-saved `base_url`), makes exactly one real outbound call through the same adapter path a run would use, and returns success/failure — nothing is written to the database, and neither the key nor the raw provider exception text is ever logged or returned (same `to_user_message` mapping runs use).

### `base_url` and SSRF

The Custom (OpenAI-compatible) provider accepts a user-supplied `base_url`, validated only for well-formedness (`http://`/`https://` scheme, non-empty, length-capped) — no allowlist of hosts or IP ranges is enforced. This is a deliberate decision, not an oversight: Forge's threat model above already establishes that the operator configuring this value is the same trusted, single operator the whole instance defends around (not a lower-trust multi-tenant user pivoting the server's network position), and Forge already has a live precedent for exactly this input shape — `FORGE_VISION_BASE_URL` — which is equally unrestricted and explicitly intended to support pointing at self-hosted/local OpenAI-compatible servers (Ollama, vLLM, LM Studio, etc.), a legitimate use case that a private-IP/loopback block would break. See [ADR-0013](../forge-docs/decisions/0013-model-playground-deepseek-and-openai-compatible-providers.md) §4 for the full assessment; if Forge's threat model ever changes (e.g. multi-tenancy is added), this decision must be revisited.

## Things intentionally out of scope

- **CSRF tokens**: the session cookie is `SameSite=Lax`, and every
  state-changing endpoint requires `Content-Type: application/json`, which
  browsers won't send cross-site without a preflight that Forge doesn't
  answer permissively (no CORS headers in production, since frontend and
  backend are same-origin behind Nginx). This is standard protection for a
  same-origin single-page app; a dedicated CSRF token was judged unnecessary
  complexity for a single-user tool with no cross-origin API consumers by
  default. The routes that take no body (Agent Sessions' deny, deny & end,
  revoke, end session and resume agent; the Trash's restore and delete
  forever; Remove demo data) are plain form posts to a browser, and
  `SameSite=Lax` still sends the cookie from another port on the same host,
  so they also refuse any request whose `Sec-Fetch-Site` is not
  `same-origin`, and any request without an `X-Forge-Request` header or a
  JSON body (403 `cross_site_request`; `app/api/deps.py::require_same_origin`).
  `PUT /api/settings/agent-event-retention` and every `/api/demo` route
  carry the same guard.
  The header check matters on the default plain-HTTP LAN setup, where
  browsers send no `Sec-Fetch-Site` at all. The app's API client sends
  `X-Forge-Request: 1` on every request; a form post can't, and a
  cross-site fetch that sets it needs a preflight Forge doesn't answer.
  Scripts calling these routes with the cookie add the header.
- **Rate limiting / brute-force lockout** on `/api/auth/unlock`: this is a
  self-hosted, typically LAN-only or single-operator tool. If you expose it
  to the internet, put it behind a reverse proxy that rate-limits, or use a
  VPN (Tailscale, WireGuard) instead.
- **PGP**: evaluated for the Crypto tools and deliberately left out rather
  than shipped half-working — see [DecisionLog.md](DecisionLog.md).
