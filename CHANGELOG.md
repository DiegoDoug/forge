# Changelog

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
