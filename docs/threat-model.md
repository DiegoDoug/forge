# Threat Model: Secrets Vault

> **Purpose:** Name the assets, trust boundaries, attackers and threats for the Secrets vault, and say plainly which ones the current code handles and which it doesn't.
> **Scope:** The vault (`app/services/secrets/`), the primitives that protect it (`app/core/security.py`), and the auth, backup, MCP and Agent Sessions paths that can reach it. Mechanism details are in [crypto-design.md](crypto-design.md), and gap IDs (G1–G15) refer to its §9.
> **Status:** Current as of 2026-12-08 (Agent Sessions v1: boundary 2, boundary 6, X7, X8, A7, T2, T7, T8 and T14–T18 updated or added; T19 agent deletes and the trash added 2026-12-08, its delete rate limit, every delete going to the Trash, and T6's stream re-check 2026-12-08; T7's guarded routes and T12's value-match check updated 2026-12-12 for the front door: `/api/demo` and its permanent demo removal, `/secrets/match`). This expands the short threat model in [Security.md](Security.md) and doesn't replace it.

---

## 1. System context

- A single-user, self-hosted FastAPI backend on SQLite (`/data/forge.db`, `Settings.database_path`), with a Next.js frontend behind the bundled Nginx (`docker-compose.yml`).
- One operator, who is also the only user. There are no accounts, roles or tenants.
- Forge doesn't terminate TLS itself. The session cookie's `Secure` flag is off by default (`session_cookie_secure=False`, `app/core/config.py`).

## 2. Assets

| ID | Asset | Where it lives |
|---|---|---|
| A1 | Secret plaintext values and metadata (username / url / notes) | Ciphertext in `secrets`, `secret_versions`. Plaintext exists only in process memory during a request. |
| A2 | AI provider API keys (managed in Settings → AI providers; stored by `services/model_playground/credentials.py`) | Ciphertext in `provider_credentials.encrypted_api_key` |
| A3 | `FORGE_MASTER_KEY` / derived root key | Env var, `.env`, or the `FORGE_MASTER_KEY_FILE` file. Process memory (`_root_key` lru_cache). |
| A4 | Master password | Typed by the user. Only the Argon2id hash is stored (`app_config.master_password_hash`). |
| A5 | Session cookie `forge_session` | Browser, in transit |
| A6 | MCP bearer tokens | Held by the MCP client. HMAC hash in `mcp_tokens.token_hash`. |
| A7 | Vault metadata: secret names, types, folders, tags, timestamps, activity messages, and each secret's Agent Sessions settings (allowed hosts, auth style, header name, Basic username) | **Plaintext** in SQLite and in backup JSON |
| A8 | Backup bundle | Downloaded JSON file, wherever the user puts it |

## 3. Trust boundaries

1. **Browser ↔ backend:** HTTP(S), authenticated by the session cookie (`app/api/deps.py::require_auth`).
2. **MCP client ↔ backend:** bearer token, only if `FORGE_MCP_ENABLED=true`. MCP code reaches the vault only through the Agent Sessions broker (`app/services/agent_sessions/`), and only for a project-bound token with `forge:secrets`. The agent never receives a vault value in a tool result: the broker uses it in an outbound call and redacts it from the response (see T8, T14–T18 for what that does and doesn't guarantee).
3. **Backend process ↔ storage:** SQLite file and Docker volume `forge-data`. Assumed readable by anyone who gets the disk or a backup.
4. **Backend process ↔ its environment:** where `FORGE_MASTER_KEY` comes from. Trusted.
5. **Backend ↔ third-party LLM providers:** decrypted provider API keys leave the process here, on purpose, and only to their own provider (see [Security.md](Security.md) "Outbound network calls").
6. **Backend ↔ agent-allowed hosts:** a vault value leaves the process here, on purpose, only through the broker: one secret, in the auth header the user chose, over HTTPS to a public address of one of that secret's allowed hosts, while an approved, unexpired grant covers that session, method and host. What the host sends back is untrusted.

## 4. Attackers in scope

| ID | Attacker | Capability assumed |
|---|---|---|
| X1 | **Data thief** | Has a copy of `forge.db`, a volume snapshot, or a backup JSON. Doesn't have `FORGE_MASTER_KEY`. |
| X2 | **Network attacker on the LAN / path** | Can reach the HTTP port, and can sniff traffic if TLS isn't used |
| X3 | **Malicious web page** in the user's browser | Can make cross-site requests (CSRF-style). Can't read responses without CORS. |
| X4 | **Cookie thief** | Got a `forge_session` value once (shared machine, sniffed HTTP, browser-profile theft) |
| X5 | **Compromised or over-broad MCP client** | Holds a valid MCP token |
| X6 | **DB tamperer** | Has write access to `forge.db` but not to the key or process |
| X7 | **Steered agent** | A project-bound MCP client acting against the user: prompt-injected by content it read, or simply wrong. Holds a valid token with `forge:secrets` and can write convincing approval reasons. |
| X8 | **Hostile or compromised allowed host** | An API the user allowed for a secret, or something answering for its name. Sees the key on every granted call and controls the response the agent reads. |

### Out of scope (explicitly not defended)

Taken from [Security.md](Security.md) and confirmed by the design:

- **Host compromise:** root, a shell as the app user, memory dumps, swap, core files, `docker inspect` (which shows the `FORGE_MASTER_KEY` env var). The key and decrypted values are in process memory (G13).
- **Malicious operator.** The operator holds the key by design.
- **Supply-chain compromise** of PyNaCl, libsodium, FastAPI, etc.
- **Multi-user isolation.** There's only one user.

## 5. Threats and current status

Status key: **Mitigated** = the code defends against it. **Partial** = it defends with caveats. **Gap** = it doesn't defend. **Accepted** = left undefended on purpose, with the reason documented.

### T1. X1 steals the database or a backup and wants secret values

- **Mitigation:** values, metadata, versions and provider keys are SecretBox ciphertext (`VaultCrypto`). The key isn't in the DB or the bundle (crypto-design §2.3, §7).
- **Caveats:**
  - Security rests entirely on the entropy of `FORGE_MASTER_KEY`. There's no work factor (G1) and no entropy check (G8), so a guessable key such as `dev-only-key-change-me` from `handout.md` can be brute-forced offline: each guess costs one BLAKE2b hash and one SecretBox open attempt.
  - If the thief also gets `.env` (often on the same host or in the same backup set), everything decrypts. The master password adds no protection here (G5).
- **Status:** **Partial.** Strong with a random 256-bit key, weak otherwise.

### T2. X1 learns what the user stores, without decrypting

- Names, types, folders, tags, timestamps, provider labels and base URLs, activity log messages (`Revealed "<name>"`), and each secret's Agent Sessions settings (allowed hosts, auth style, header name, Basic username) are all plaintext in the DB and the backup (G6).
- **Status:** **Gap.** An attacker learns which services and accounts the user holds credentials for, and when they were used.

### T3. X1 cracks the master password hash offline

- Argon2id at INTERACTIVE limits (G10), with an 8-character minimum and no strength rule (`app/schemas/auth.py`).
- **Impact is limited:** the password isn't the data key. Cracking it gives a login to a *running* instance, not plaintext from the stolen DB. It matters if the user reuses the password elsewhere.
- **Status:** **Partial.**

### T4. X2 brute-forces `/api/auth/unlock`

- Each guess costs an Argon2id verify on the server (about 64 MiB of memory), which slows guessing somewhat. There's no rate limit, lockout or delay (`app/api/routes/auth.py`).
- **Status:** **Accepted** (documented in [Security.md](Security.md) "Things intentionally out of scope"). The mitigation is a deployment step: a rate-limiting reverse proxy or VPN.

### T5. X2 sniffs traffic

- Over plain HTTP, the master password (at unlock), the session cookie, and revealed secret values all cross the network in cleartext. `Secure` is off by default.
- **Status:** **Gap by default.** Mitigated only when the operator deploys TLS and sets `FORGE_SESSION_COOKIE_SECURE=true` ([Deployment.md](Deployment.md)).

### T6. X4 replays a stolen session cookie

- The token is valid until `expiry` (12 h default). `/api/auth/lock` only deletes the browser's copy (G9). There's no server-side session list to revoke one session. Lock and password change do end every open Agent Sessions stream, and the stream re-checks the cookie on each ping, so an already-open stream doesn't outlive its session; a copied cookie can still reconnect until it expires.
- Full revocation is possible only by changing the master password (which changes the HMAC key) or `FORGE_MASTER_KEY`.
- The token isn't bound to IP, user-agent or a nonce.
- **Status:** **Partial.** HttpOnly blocks JavaScript theft (XSS can't read it), but replay of a copied cookie works.

### T7. X3 makes cross-site requests (CSRF)

- `SameSite=Lax` on the cookie (`session_cookie_kwargs`), so browsers don't send it on cross-site POST/PATCH/DELETE subrequests.
- CORS middleware is added only when `FORGE_CORS_ORIGINS` is set (`app/main.py::create_app`). When it is set, `allow_credentials=True` with `allow_methods=["*"]` and `allow_headers=["*"]` for those origins, so every listed origin must be trusted.
- `SameSite=Lax` still sends the cookie on requests from another port of the same host (same-site). JSON routes are covered by their `application/json` content type, which a form can't send and a cross-origin fetch can't send without a CORS preflight Forge doesn't answer. The body-less Agent Sessions routes (deny, deny & end, revoke, end session, resume agent), the Trash's restore and delete forever, `PUT /api/settings/agent-event-retention` and every `/api/demo` route (`SameOriginDep` on the router, so Remove demo data's permanent delete can't be triggered cross-site) go through `app/api/deps.py::require_same_origin`: it refuses a browser `Sec-Fetch-Site` other than `same-origin` or `none`, and requires an `X-Forge-Request` header or a JSON content type (403 `cross_site_request`). The header check matters on plain-HTTP LAN origins, where browsers send no Fetch Metadata.
- There's no CSRF token. GET `/api/secrets/{id}?reveal=true` is a state-reading GET. Lax cookies *are* sent on top-level GET navigations, but without CORS the attacking page can't read the response.
- **Status:** **Mitigated for default config** (empty CORS list). Depends on the operator not listing untrusted origins.

### T8. X5 (MCP) exfiltrates vault contents

- Only `app/services/agent_sessions/` may reach the vault owner (`app/services/secrets/`) from MCP code, and only it calls `decrypt_for_broker`. Nothing else reachable from `app/mcp` imports the vault key (`get_vault_crypto`/`VaultCrypto`) or the Model Playground credential store. `tests/test_mcp_tools_static_checks.py` enforces this over the transitive import graph (function-level imports included), and over every module in `app/` for the broker's private modules and `decrypt_for_broker` (imported or used as an attribute), with planted violations proving each check fires.
- No tool returns a value. Without a project-bound token, `forge:secrets` and a user-approved grant, no tool even uses one. `forge:secrets` can't be granted to an unbound token, and grants can be decided only from the browser session.
- MCP token hashes are HMAC-keyed on the root key (crypto-design §6), so a dumped `mcp_tokens` table can't be checked offline without the key.
- **Status:** **Mitigated** for reading values back. Using a key the user approved is by design; its misuse is T14–T18.

### T9. X6 tampers with ciphertext in the DB

- Changing bytes inside a blob → Poly1305 rejects it, `CryptoError`, generic 500 (G14). **Detected.**
- Swapping whole blobs between rows or columns (secret A's value into secret B, an old version into the current value, a provider key into a secret) → **decrypts cleanly**, because there's no AAD or row binding (G4).
- Deleting `secret_versions` rows, or editing plaintext columns (names, folder, tags), → not detectable.
- **Status:** **Partial.** Bit-level integrity is protected. Structural integrity isn't.

### T10. Malicious or wrong backup import

- `import_backup` wipes all vault and notes data and inserts whatever the bundle has. It doesn't check the bundle's integrity or whether it decrypts under the current key (G11). Auth is required (`routes/settings.py` uses `AuthDep`), so this needs a session (X4) or the user being tricked into importing a file.
- Same blob-swap issue as T9.
- **Status:** **Gap**. Destructive with no confirmation token or pre-import validation in the backend.

### T11. Root key misconfiguration

- A missing `FORGE_MASTER_KEY_FILE` silently falls back to `FORGE_MASTER_KEY` (G7). An operator who thinks they moved to Docker secrets may still be running on an old or dev env value.
- Losing the key is unrecoverable, and there's no rotation path (G2). Rotating means losing every encrypted value plus all sessions and MCP tokens.
- **Status:** **Gap** (operational).

### T12. Plaintext exposure through logs or responses

- `services/secrets/` has no logging calls. Unhandled exceptions are logged server-side with a generic client message (`app/core/errors.py`).
- Values come back only from `GET /secrets/{id}?reveal=true` and `GET /secrets/{id}/versions/{vid}`. Create and update responses return `value=None` (`routes/secrets.py`).
- Reveal of the current value writes an `ActivityLog` row. Reveal of a historical version does **not** (G12).
- `POST /api/secrets/secrets/match` (held pastes and `.env` import) decrypts stored secrets with the given names and answers only an id and whether each submitted value equals the stored one. It returns no value, but it writes no `ActivityLog` row and has no rate limit (up to 500 items a request), so a session holder can confirm guesses of a named secret's value without an audit entry. A session can already reveal values, so this adds no access; it widens the audit gap (G12).
- **Status:** **Partial.** No plaintext leak found, but the audit trail is incomplete.

### T13. Crypto tools mistaken for client-side encryption

- `/api/crypto/*` (AES, RSA, ECDSA, JWT) runs on the server. Passphrases, plaintexts and private keys are sent in request bodies, over HTTP unless TLS is set up (crypto-design §8). Generated private keys come back unencrypted.
- These tools don't touch the vault key or vault data.
- **Status:** **Accepted by design**, but users should know that "encrypt with a passphrase" here isn't end-to-end.

### T14. X7 misuses an approved key within the allowed hosts

- A grant lets the agent send any request with that method to any path on that host until it ends. A steered agent can delete, publish or overspend with a key the user meant for something narrow, and Forge can't tell a good request from a bad one.
- One method per grant holds at the HTTP layer only. Forge refuses the method-override headers (`X-HTTP-Method-Override`, `X-HTTP-Method`, `X-Method-Override`), but an API that reads the method from a query or body parameter (`?_method=DELETE`) can still be told to act as another method, and the timeline records the request's own method.
- Limits: per-secret allowed hosts; one method per grant (extra methods only if the user ticks them); 5, 15 or 60 minutes; one session; every call on the live timeline with method, host, path and status; Revoke on the grants rail; "Deny & end session" pauses the token at once. The agent's reason is shown marked as agent-written and unverified. A grant covers the key and the form the user approved: rotating the value or changing how it is sent (auth style, header name, basic role or username) revokes approved grants in the same write, so a new key or form always needs a new approval.
- **Status:** **Accepted residual risk.** Choose narrowly scoped keys; the Agent access form says an agent can do anything the key can.

### T15. X7 wears the user down (approval fatigue)

- An agent can ask repeatedly, with persuasive reasons, hoping for a reflexive Allow.
- Limits: at most 3 pending requests per session, each lapsing after 5 minutes; requests for a scope already granted reuse it instead of asking again; the card has no default button and never takes focus, so Enter or a stray click can't approve; it names the requester by the token's name, which only the user sets (the agent's self-reported name is shown marked unverified, and never in a browser notification), and shows past use of the secret and what is being granted before the reason; "Deny & end session" stops the agent in one click; denied requests tell the agent not to ask again.
- **Status:** **Partial.** The UI resists accidents; it can't stop a user who approves without reading.

### T16. X7 or X8 points the call somewhere else (SSRF, DNS rebinding)

- Only `https://` on port 443, no IP-literal hosts, no userinfo; the host must be on the secret's list after one shared normalization (lowercase, trailing dot, IDNA). Forge resolves once, refuses unless every address is public, connects to the checked address with SNI and certificate validation against the hostname, ignores proxy environment variables and doesn't follow redirects. `Host`, `Accept-Encoding`, hop-by-hop, `Proxy-*` and forwarding headers are Forge's, so a request can't be re-routed by headers.
- **Status:** **Mitigated** for reaching internal addresses through the broker. An allowed host that itself proxies elsewhere is the user's choice of host.

### T17. X8 reflects the key back to the agent

- A host can echo the credential it received (debug endpoints, error pages, request echo services).
- Forge strips credential headers (`Authorization`, `Set-Cookie`, …) from responses, decompresses the body (unknown encodings fail closed) and redacts every form of the value it can predict: raw, base64 (standard, URL-safe, padded or not), percent-encoded (Python and JavaScript styles), JSON-string escaped (with or without `\/`), hex, and the Basic `user:password` pair, before truncating. Secrets under 16 characters can't be agent-enabled, so short values aren't guessable from context.
- A host that transforms the key some other way (splits it, reverses it, hashes then reveals part of it, encrypts it to the agent) defeats redaction.
- **Status:** **Partial / accepted residual risk.**

### T18. X7 mints a new credential with an approved key (eng review D21)

- If the key can create keys (an admin token, an account API key, an OAuth client secret), a granted call can create a fresh credential and the API returns it in the response. That new value is not in the vault, so Forge doesn't know to redact it, can't revoke it, and it outlives the grant.
- The Agent access form warns about this, and the README and docs don't claim that an agent never ends up holding a credential.
- **Status:** **Accepted residual risk.** Mitigation is the user's choice of key: give agents scoped keys that can't create keys.

### T19. X7 deletes the user's notes and documents

- A bound token with `forge:delete` can delete any note or document in its project, including ones the user wrote; a prompt-injected agent may do so on purpose.
- Limits: `confirm: true` must be in the structured call; the delete moves the item to the Trash (`deleted_at`), where it is hidden from the agent too and the user can restore it, tags and links included, for 30 days; the timeline row names the item's title; the Trash shows which token deleted it. The agent has no way to reach the Trash (it is `/api` only, browser session). Unbound tokens' and browser deletes go to the same Trash, so no MCP token can delete an item for good.
- Per-token delete rate limit: any MCP token can delete at most 10 notes or documents per minute (`app/mcp/tools/_common.py::rate_limited_delete`, sliding window in memory); past that the call fails with `[delete_rate_limited]` and nothing is deleted, and a bound token's first refusal in each window goes on its timeline (`delete_refused`). A burst can still trash 10 items a minute, and a restart resets the window.
- **Status:** **Partial.** Slowed to 10 a minute and recoverable for 30 days; after that, gone.

## 6. Summary matrix

| Threat | Status | Main gap(s) |
|---|---|---|
| T1 DB/backup theft → values | Partial | G1, G5, G8 |
| T2 DB/backup theft → metadata | Gap | G6 |
| T3 Offline password crack | Partial | G10 |
| T4 Online unlock brute force | Accepted | (no rate limit) |
| T5 Traffic sniffing | Gap by default | Secure cookie off, no TLS in-app |
| T6 Cookie replay | Partial | G9 |
| T7 CSRF | Mitigated (default config) | CORS list must be trusted |
| T8 MCP exfiltration | Mitigated (broker only) | n/a |
| T9 DB tampering | Partial | G4 |
| T10 Backup import abuse | Gap | G11 |
| T11 Key misconfig / rotation | Gap | G2, G7 |
| T12 Plaintext in logs/audit | Partial | G12 |
| T13 Server-side crypto tools | Accepted | n/a |
| T14 Misuse within allowed hosts | Accepted | key scope is the user's |
| T15 Approval fatigue | Partial | user attention |
| T16 SSRF / DNS rebinding | Mitigated | n/a |
| T17 Key reflection by a host | Partial | non-standard transforms |
| T18 Credential minting | Accepted | key scope is the user's |
| T19 Agent deletes user items | Partial | 30-day trash, 10 deletes/minute per token |

## 7. Suggested hardening, roughly by value per effort

These are suggestions, not commitments. None of them is implemented.

1. Refuse to start when `FORGE_MASTER_KEY_FILE` is set but unreadable, and warn on short keys (G7, G8).
2. Add `VaultCrypto` tests for tampered-ciphertext and wrong-key rejection (G15).
3. Log an `ActivityLog` row on version reveal (G12).
4. Derive separate subkeys from the root key for encryption, session HMAC and MCP HMAC (e.g. BLAKE2b with `person=` / `key=`, or HKDF) (G3).
5. Bind ciphertext to its row: move to `crypto_aead_xchacha20poly1305_ietf` with AAD = table/column/row id, and add a version byte to the blob (G4, and prepares for G2).
6. Add a key-rotation command that re-encrypts all rows under a new key (G2).
7. Validate backup bundles before the destructive delete, at least by trial-decrypting one blob (G11).
8. Use a server-side session id (or a per-session nonce plus a revocation list) so Lock really revokes (G9).
9. Consider encrypting secret names and metadata, at the cost of losing SQL `ilike` search (G6).
