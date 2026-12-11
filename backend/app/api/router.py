from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import (
    agent_sessions,
    auth,
    converters,
    crypto,
    demo,
    documents,
    generators,
    ingest,
    knowledge,
    mcp_tokens,
    model_playground,
    notes,
    project_init,
    projects,
    prompt_studio,
    search,
    secrets,
    settings,
    trash,
    workbench,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(auth.router)
api_router.include_router(secrets.router, prefix="/secrets")
# Compatibility alias for the pre-rename path — proxies to the same handler,
# not a second implementation. See ADR-0006.
api_router.include_router(secrets.router, prefix="/vault")
api_router.include_router(generators.router)
api_router.include_router(crypto.router)
api_router.include_router(converters.router)
api_router.include_router(notes.router)
api_router.include_router(documents.router)
api_router.include_router(ingest.router)
api_router.include_router(search.router)
api_router.include_router(settings.router)
api_router.include_router(workbench.router)
api_router.include_router(project_init.router)
api_router.include_router(prompt_studio.router)
api_router.include_router(model_playground.router)
api_router.include_router(projects.router)
api_router.include_router(knowledge.router)
api_router.include_router(mcp_tokens.router)
api_router.include_router(agent_sessions.router)
api_router.include_router(trash.router)
api_router.include_router(demo.router)
