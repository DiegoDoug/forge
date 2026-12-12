# Folder structure

```
forge/
├── backend/
│   ├── app/
│   │   ├── main.py              FastAPI app factory, lifespan (migrations, cleanup threads)
│   │   ├── core/                 config, security (encryption/sessions), errors, version
│   │   ├── database/              async SQLAlchemy engine/session
│   │   ├── models/                 SQLModel tables — single source of truth for schema
│   │   ├── schemas/                Pydantic request/response models, per feature
│   │   ├── services/               business logic, one subpackage per feature
│   │   │   ├── secrets/
│   │   │   ├── agent_sessions/     Agent Sessions broker: sessions, grants, timeline, outbound HTTPS call-through
│   │   │   ├── notes/
│   │   │   ├── generators/
│   │   │   ├── crypto/
│   │   │   ├── converters/         cron parsing + a small provider registry (providers/) wrapping ingest/
│   │   │   ├── ingest/             ported from the standalone Ingest project
│   │   │   ├── search/
│   │   │   ├── trash/              deleted notes/documents: list, restore, delete forever, 30-day purge
│   │   │   └── settings/
│   │   └── api/
│   │       ├── deps.py             auth dependency, session helpers
│   │       ├── router.py           aggregates every feature router under /api
│   │       └── routes/             one router file per feature
│   ├── alembic/                    migrations
│   ├── requirements.txt
│   └── Dockerfile
│
├── frontend/
│   ├── app/
│   │   ├── (auth)/                 setup, unlock — no sidebar
│   │   └── (app)/                  every real page — wrapped in AuthGate + shell
│   ├── features/                   one folder per feature: api.ts + components
│   │   ├── secrets/
│   │   ├── agent-sessions/          sessions list/detail, timeline, approval card, live-events stream
│   │   ├── notes/
│   │   ├── generators/
│   │   ├── crypto/
│   │   ├── converters/
│   │   ├── utilities/
│   │   ├── ingest/
│   │   ├── home/                    Home: detected panel, pinned tools, recent tools, notes and documents
│   │   ├── demo/                    Load demo data (Home) and Settings → Demo data
│   │   ├── tools/                   Tools page and /tools/[id]: per-tool components, icons, input
│   │   ├── workbench/               /api/workbench client and the pin picker Home uses
│   │   ├── search/
│   │   ├── settings/
│   │   ├── trash/                   Trash page data (restore, delete forever)
│   │   └── auth/
│   ├── components/
│   │   ├── ui/                     shadcn/ui primitives (Base UI-based)
│   │   ├── app-shell/               sidebar, topbar, mobile nav
│   │   ├── held-paste/              paste routing hook shared by notes and documents (held secrets, .env import)
│   │   └── command-palette/         ⌘K provider + dialog
│   ├── lib/                         api client, nav registry, tool registry (tool-ids.json), detect(), formatting, utils
│   ├── hooks/
│   ├── e2e/                         browser E2E for Agent Sessions, the Trash and the front door (run.sh, Playwright; not run in CI)
│   └── Dockerfile
│
├── docker/
│   └── nginx.conf                   single-entrypoint reverse proxy for production
├── docs/                            this folder
├── docker-compose.yml
└── .env.example
```

## Conventions

- **Features don't import from each other.** `features/secrets` never imports
  from `features/notes`, and vice versa. Anything genuinely shared (the API
  client, formatting helpers, shared UI) lives in `lib/` or `components/`.
- **`api.ts` is the only file in a feature that knows backend endpoint
  shapes.** Pages and components call hooks it exports
  (`useSecrets`, `useSecretsMutations`, ...), never `fetch` directly.
- **Backend routers are thin.** Validation lives in Pydantic schemas,
  business logic lives in `services/`, routers just wire the two together
  and shape the HTTP response.
- **Models are the schema source of truth.** The initial Alembic migration
  builds tables from `SQLModel.metadata` directly rather than duplicating
  column definitions by hand; every migration after that is explicit (see
  [Database.md](Database.md)).
