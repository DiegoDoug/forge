# Forge

Forge is a self-hosted developer toolbox that combines a password/secrets
manager, a notes board, code/crypto utilities, and a universal format
converter into one application you run on your own hardware.

![Pasting a token on Home, then a connection string into a document, which Forge offers to move to the vault](docs/images/paste-flow.gif)

## Features

- **Secrets** — encrypted secret storage with folders, tags, favorites, and version history
- **Paste routing** — paste a key, token, connection string or private key into a note or document and Forge holds it before it is saved: **Move to vault** stores it as a secret and leaves `[secret: name]` in the text, **Keep as text** pastes it, Esc pastes nothing. A `.env` block, or a paste with several secrets, opens an import table instead. Secrets also has **Import .env**
- **Notes** — notes and documents in one list you can search, filter by type, tag and project, and link to each other. Notes also lay out on a drag-and-resize sticky board with Markdown; documents open in a rich text editor with history and export to TXT, Markdown, Word (.doc/.docx), PDF, and XML. Deleted notes and documents wait in the **Trash** for 30 days
- **Home** — paste a token, JSON, cron expression, timestamp, key or connection string and Forge recognises it, decodes it in your browser, and offers the next step (open the right tool, copy a field, save it as a secret or note). Pinned tools, recent tools and recent notes and documents sit underneath
- **Tools** — 30 tools on one filterable page, each at its own URL: JSON/YAML/XML/CSV, diff, regex, cron, timestamps, time zones, colors, Base64, URL/Unicode, QR codes, hashing and checksums, JWT decode/verify/build, AES-256-GCM, RSA, ECDSA, password/UUID/NanoID/API key generators, and document conversion (PDF, Office, HTML, images, audio) into clean Markdown
- **Agent Sessions** — connect Claude Code (or another MCP client) to one project with a project-bound token, watch what it does on a live timeline, and approve, per request, when it wants to call an API with one of that project's secrets. Forge makes the call and redacts the key from the response; while a grant lasts, the agent can do anything that key can do on the hosts you allowed, so give agents narrowly scoped keys (see [docs/Security.md](docs/Security.md)). Notes and documents an agent deletes go to the Trash too
- **Command palette** — Ctrl+K reaches every page, tool, secret, note and document. Text you paste into a search box never leaves the page as a search
- **No queries in logs** — the server's access logs (nginx and the backend) record paths, never query strings, and a malformed search is rejected without echoing what you typed. To check it, search for a made-up word such as `zzmarker42`, then run `docker compose logs nginx backend frontend | grep zzmarker42`: it prints nothing

## Requirements

- Docker
- Docker Compose

## Installation

1. Clone the repository and enter it:
   ```bash
   git clone <repo-url> FORGE
   cd FORGE
   ```

2. Create your environment file:
   ```bash
   cp .env.example .env
   ```

3. Open `.env` and set `FORGE_MASTER_KEY` to a random value:
   ```bash
   openssl rand -base64 32
   ```

4. Build and start the app (the first build takes a few minutes):
   ```bash
   docker compose up --build -d
   ```
   `docker compose ps` shows `backend` and `frontend` as `healthy` once they're ready.
   Database migrations run on their own when the backend starts.

5. Open `http://localhost:8585` in your browser (or the port you set as `FORGE_PORT` in `.env`) and follow the setup screen to create your master password.

6. To look around before adding your own data, click **Load demo data** on Home. It is offered only while Forge is empty; the demo items carry a `demo` tag, and **Settings → Demo data** removes them after you confirm. Removal deletes everything tagged `demo` for good (it skips the Trash), including items you tagged `demo` yourself.

### Plain HTTP on your network

Forge serves plain HTTP on port 8585 of every network interface. Anyone who
can see the traffic between your browser and Forge (others on a shared or
public Wi-Fi, for example) can read what you send, including secret values
you reveal or save and your master password when you unlock. On a network you
don't fully trust, bind the port to `127.0.0.1` or put Forge behind a reverse
proxy with TLS; see [docs/Deployment.md](docs/Deployment.md#tls).

## Upgrading

Pull, rebuild and restart:

```bash
git pull
docker compose up --build -d
```

Migrations run on their own. Read [CHANGELOG.md](CHANGELOG.md) before
upgrading across a milestone: M1 replaced the Workbench with Home, merged
Converter and Developer Toolkit into Tools, and removed Prompt Studio and Model
Playground (their provider keys moved to Settings → AI providers); M2 folded
Documents and Knowledge into Notes. Old URLs redirect, and saved pins are
mapped for you.

## Documentation

Full documentation is available in the [docs](docs) folder, including architecture, development setup, deployment, security, and API reference.

## License

MIT
