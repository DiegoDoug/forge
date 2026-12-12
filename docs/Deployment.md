# Deployment

## Docker Compose (recommended)

```bash
cp .env.example .env
# edit .env: set FORGE_MASTER_KEY
docker compose up --build -d
```

This starts three containers — `backend`, `frontend`, `nginx` — and one
named volume, `forge-data`, mounted at `/data` in the backend container. It
holds the SQLite database, uploaded-file scratch space, and Ingest job
artifacts. Everything else is stateless and can be recreated freely.

Forge is served on `http://localhost:${FORGE_PORT:-8585}`.

## Required configuration

`FORGE_MASTER_KEY` is the only required setting. Generate one with:

```bash
openssl rand -base64 32
```

This key encrypts every secret at rest and signs session cookies. It
never touches the database — losing it means losing access to every stored
secret, with no recovery path. Treat it like a root password: store it in a
password manager or your infrastructure's secret store, not just in `.env`
on the host.

## Docker Secrets

For orchestrators that support secret files (Swarm, some Compose setups),
set `FORGE_MASTER_KEY_FILE` to a path instead of `FORGE_MASTER_KEY` directly
— the file's contents win over the environment variable if both are set.

## TLS

Forge itself doesn't terminate TLS. Put it behind a reverse proxy that does
(Caddy, Traefik, Nginx Proxy Manager, Cloudflare Tunnel, Tailscale) and once
traffic is HTTPS end-to-end, set:

```
FORGE_SESSION_COOKIE_SECURE=true
```

Leaving this `false` (the default) over plain HTTP is intentional — a
`Secure` cookie is silently dropped by browsers on non-HTTPS origins, which
would otherwise brick login for the common "just run it on my LAN" case.

## Backups

Two options, both accessible from **Settings → Backup** in the UI:

- **Application-level export**: a JSON bundle of folders/tags/secrets
  (still encrypted — useless without `FORGE_MASTER_KEY`) and notes. Safe to
  store anywhere; doesn't touch the live database file. Each secret's Agent
  access settings come along but are restored turned off (the bundle carries
  no projects), and importing ends any live agent grants first. Since
  backup version 2 it also carries your app settings (theme and the agent
  timeline retention saved in Settings, never the master password), which
  an import restores; older version 1 files still import and leave the
  current settings as they are.
- **Volume-level backup**: snapshot the `forge-data` volume directly
  (`docker run --rm -v forge-data:/data -v $(pwd):/backup alpine tar czf
  /backup/forge-data.tgz /data`) while the backend is stopped, for a
  full point-in-time copy including anything outside the app-level export.

## Vision-assisted Ingest (optional)

Off by default. Enabling it lets Ingest use a vision-capable LLM to caption
images and transcribe scanned/image-only PDFs, which MarkItDown's
text-extraction-only pipeline otherwise returns empty for. Uses the OpenAI
client interface, so any OpenAI-compatible endpoint works.

```
FORGE_VISION_ENABLED=1
FORGE_VISION_API_KEY=sk-...
FORGE_VISION_BASE_URL=            # blank = OpenAI; set for Azure/OpenRouter/local vLLM
```

Any failure (bad key, rate limit, timeout) falls back to the normal
MarkItDown output rather than failing the conversion.

## MCP server for Claude / Claude Code (optional)

Off by default. Exposes a scoped MCP endpoint at `/mcp`, proxied by nginx
alongside `/api/*` — no new container, no new published port. Claude can
search, retrieve, create/update/delete Notes/Documents/Projects, shape the
knowledge graph, and persist memory across sessions — see
[MCP_Usage.md](MCP_Usage.md) for the full tool/resource list and worked
examples.

```
FORGE_MCP_ENABLED=true
FORGE_MCP_BOOTSTRAP_ENABLED=true
FORGE_MCP_BOOTSTRAP_TOKEN=           # openssl rand -base64 32
```

Provision the persistent token Claude actually uses (the bootstrap token
above is for this one call only — it never works against `/mcp` itself):

```bash
curl -X POST http://localhost:${FORGE_PORT:-8585}/api/mcp/tokens \
  -H "Authorization: Bearer $FORGE_MCP_BOOTSTRAP_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "Claude Code", "scopes": ["forge:read"]}'
```

The bootstrap token creates the **first** token only, and only an unbound
one. Once any token exists (revoked ones count), it gets 403
`bootstrap_closed`; create further tokens, project-bound ones (needed for
Agent Sessions and `forge:secrets`), and list or revoke tokens while signed
in, under **Settings → Claude / MCP access**. Keep it out of agents'
environments and turn it off as below once setup is done.

The response's `token` field is shown exactly once — save it, then point
Claude Code at it: `claude mcp add --transport http forge https://your-host/mcp --header "Authorization: Bearer <token>"`.
Once you've provisioned that first token, set
`FORGE_MCP_BOOTSTRAP_ENABLED=false` and redeploy — this closes the bootstrap
route entirely without affecting already-issued persistent tokens. See
[Security.md](Security.md#mcp-access-phase-11-off-by-default) for the full
auth model.

## Agent timeline retention

Each Agent Session's timeline (Agent Sessions page) keeps its events for 90
days by default. Forge deletes older events about a minute after it starts
and then once an hour; sessions and their grants are kept, so an old
session's timeline just starts later, with a note saying older events were
removed.

Change it in **Settings → Agent timeline retention** (whole days, 0 to
36500; 0 keeps everything). The value is saved in the database and read on
every prune, so it takes effect at the next hourly prune with no restart;
nothing is deleted at the moment you save. A value saved there overrides
the environment default below; **Use default** clears it.

The default, used until a value is saved in Settings, comes from `.env`:

```
FORGE_AGENT_EVENT_RETENTION_DAYS=90   # whole days, 0 to 36500; 0 keeps everything
```

A value outside that range, or not a whole number, stops Forge at startup
with an error naming the variable. Each prune that removes events logs one
INFO line with the count and the cutoff. The saved setting is part of the
Settings backup (version 2), so a restore brings it back; a backup taken
while the default was in use restores "use the default".

The Trash (every deleted note and document, except demo data removed
under **Settings → Demo data**, which is deleted for good) keeps items
for a fixed 30 days; that is not configurable.

## Updating

```bash
git pull
docker compose up --build -d
```

Migrations run automatically on backend startup — there's no separate
migration step.

**Upgrading to the agent write tools.** Project-bound MCP tokens that already
have `forge:write` can now create, edit and link notes and documents in their
project and edit its name, description and color; with `forge:delete` they can
delete notes and documents there, including ones you wrote (deletes go to
the Trash, where you can restore them for 30 days). Those
scopes did little on a bound token before, so review your bound tokens under
**Settings → Claude / MCP access** after upgrading and remove `forge:delete` where an
agent doesn't need it.

## Health checks

Both `backend` and `frontend` containers define a `HEALTHCHECK`
(`/health` on port 8000 and `/` on port 3000, both checked from inside the
container). `docker compose ps` reflects their status. `frontend` waits for
`backend` to report healthy before starting; `nginx` starts after both
containers have started, without waiting for their health checks.

The frontend's Next.js server listens on `0.0.0.0` (set by `HOSTNAME` in
`frontend/Dockerfile`). Docker sets `HOSTNAME` to the container id, and with
that value the server listens only on the container's own address, so its
health check fails. Keep that line if you change the image.
