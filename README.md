# Forge

Forge is a self-hosted developer toolbox that combines a password/secrets
manager, a notes board, code/crypto utilities, and a universal format
converter into one application you run on your own hardware.

## Features

- **Secrets** — encrypted secret storage with folders, tags, favorites, and version history
- **Notes** — drag-and-resize sticky note board with Markdown support and full-text search; deleted notes and documents wait in the **Trash** for 30 days
- **Documents** — rich text editor with pin/history sidebar and export to TXT, Markdown, Word (.doc/.docx), PDF, and XML
- **Converter** — JSON/YAML/XML/CSV formatting, regex tester, URL/Unicode tools, cron parser, diff viewer, timestamp converter, and document conversion (PDF, Office, HTML, images, audio) into clean Markdown
- **Developer Toolkit** — one page gathering three sets of tools:
  - *Generators* — passwords, UUIDs, NanoIDs, random bytes, API keys, JWT secrets
  - *Crypto* — Base64, hashing, AES-256-GCM, JWT decode/verify/build, RSA, ECDSA
  - *Utilities* — QR code generator, checksum/file hashing, color picker, timezone converter
- **Agent Sessions** — connect Claude Code (or another MCP client) to one project with a project-bound token, watch what it does on a live timeline, and approve, per request, when it wants to call an API with one of that project's secrets. Forge makes the call and redacts the key from the response; while a grant lasts, the agent can do anything that key can do on the hosts you allowed, so give agents narrowly scoped keys (see [docs/Security.md](docs/Security.md)). Notes and documents an agent deletes go to the Trash too
- **Workbench & search** — a customizable home screen of pinned tools, recent activity, and quick actions, plus a command palette (Ctrl+K) across the whole app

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

## Documentation

Full documentation is available in the [docs](docs) folder, including architecture, development setup, deployment, security, and API reference.

## License

MIT
