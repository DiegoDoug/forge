# Changelog

## M3: storage routing and first run

Secrets pasted where they don't belong get a way into the vault, and a new
install has something to try
(design: [docs/designs/forge-front-door.md](docs/designs/forge-front-door.md)).

### Added
- **Move to vault / Keep as text.** Paste a key, token, connection string
  with a password, or private key into a note or document and Forge holds the
  paste: nothing goes into the editor, so nothing is autosaved or kept in the
  document's history, until you choose. The chip names what it found and
  suggests a name (`postgres-url`, `github-token`, ...). **Move to vault**
  saves it as a secret and puts `[secret: name]` in the text; when the paste
  had other text around the secret, that text goes in as pasted. **Keep as
  text** pastes it as is. Esc, clicking or typing elsewhere, or leaving the
  editor pastes nothing. Every such paste asks again.
- A name that is already taken never creates a second secret: **Use
  existing** (offered when the stored value is the same) or **Rename**.
- **Import .env** on Secrets, and the same review table when a `.env` block or
  a paste with several secrets lands in an editor. Pick rows, edit names,
  reveal values, and choose Overwrite or Skip for names that exist. The import
  runs row by row: the summary lists what was created, overwritten, skipped or
  failed (with the reason), and importing again retries only the failed rows.
- **Load demo data** beside Home's examples while Forge is empty: three
  secrets, three notes and a document, all tagged `demo`. **Settings → Demo
  data** removes them for good after showing the counts.
- `POST /api/secrets/secrets/match` (does a secret with this name exist, and
  does it hold this value; compared on the server) and `GET/POST/DELETE
  /api/demo`.
- README: a GIF of the paste flow, and a note on what plain HTTP on a shared
  network exposes.

## M2: one Notes space

Notes, documents and the Knowledge Hub are one place
(design: [docs/designs/forge-front-door.md](docs/designs/forge-front-door.md)).

### Added
- **Notes** lists notes and documents together, newest first. Show All, Notes
  or Docs; filter by tags and project (the project menu ends with "Manage
  projects"); search both at once. An untitled note lists under its first
  line.
- **List / Board** toggle. Board is the sticky-note board and shows notes
  only: Docs is disabled there ("Board view shows notes only") and leaving
  Board brings back the type you had. Search and tag filters dim the notes
  that don't match instead of moving anything.
- Documents open in an editor pane beside the list, with autosave, project,
  pin, tags and links, export and delete. A note opens highlighted on the
  board.
- Home's recent list shows notes and documents, each with its type icon.

### Changed
- The sidebar reaches its final five: Home, Secrets, Notes, Tools, Agents.
  Documents and Knowledge are no longer separate entries.
- A saved **Documents** pin becomes **Notes** (once, if Notes is already
  pinned).

### Redirects
- `/documents?open=<id>&project_id=<id>` opens that document in Notes with
  the project filter set. `/knowledge` keeps its type, tag and project
  filters; a search query in an old link is dropped, so it never moves into a
  new URL. Search text in Notes stays out of the URL too.

## M1: front door

Forge's first screen and navigation, rebuilt around what you came to do
(design: [docs/designs/forge-front-door.md](docs/designs/forge-front-door.md)).

### Added
- **Home** replaces the Workbench. Paste a JWT, JSON, cron expression,
  timestamp, base64, PEM key, `.env` block or connection string, and Forge
  says what it is, decodes it in the browser, and offers the next step: open
  it in the right tool, copy a field, or save it as a secret or a note.
  Sensitive fields stay hidden until you click Reveal.
- **Tools**: one page listing every tool (30 of them) with a filter and
  category chips (Format, Encode, Crypto, Generate, Files). Each tool has its
  own URL (`/tools/jwt`, `/tools/cron`, …), opens with its input focused, and
  offers "Try an example".
- Pinned tools on Home can be reordered in place (drag, or Alt+Up/Down on a
  pin's handle). Recent tools are remembered in this browser only.
- Ctrl+K lists every tool. On Home it focuses the paste box instead.
- Settings has anchors for each card and a new **AI providers** card.

### Changed
- The sidebar has five entries: Home, Secrets, Notes, Tools, Agents, with
  Trash and Settings at the bottom. Documents and Knowledge show under Notes.
  Projects and Project Init are linked from the Agents page header and from
  Ctrl+K.
- JWT decoding and the cron explanation run in the browser.
- Pins saved by earlier versions are mapped on read: Converter and Developer
  Toolkit become Tools; Search, Prompt Studio and Model Playground are
  dropped. New installs pin Secrets, Notes, JWT, JSON and Base64.

### Removed
- **Prompt Studio** and **Model Playground** pages. `/prompt-studio` goes to
  Home; `/model-playground` goes to Settings → AI providers, where the
  provider keys Project AI uses now live. Project AI is unchanged.
- The MCP tools `forge_list_prompts` and `forge_get_prompt`. For one release
  a call to either returns an error starting `tool_removed:`.

### Redirects
Old URLs keep working: `/converters`, `/developer-toolkit` (with its `?tab=`),
`/ingest`, `/generators`, `/crypto` and `/utilities` all land on `/tools`.

### Privacy
- Text pasted into a search field (Home, Ctrl+K, Notes, Documents, Knowledge)
  is never sent as a search. The field says "Pasted input stays local · Clear
  to search" until you clear it.
- Server logs never record query strings: nginx logs the path only, uvicorn's
  access log drops the query, and database logging never includes bound
  parameters. To check on your own install:

  ```bash
  curl -s "http://localhost:8585/api/search?q=forge-log-marker" >/dev/null
  docker compose logs nginx backend frontend | grep forge-log-marker   # prints nothing
  ```
