from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import AuthDep, SameOriginDep, SessionDep
from app.core.config import MAX_AGENT_EVENT_RETENTION_DAYS, get_settings
from app.core.version import VERSION
from app.schemas.settings import (
    AboutOut,
    AgentEventRetentionIn,
    AgentEventRetentionOut,
    BackupImportIn,
    BackupOut,
    ThemeIn,
)
from app.services.settings import backup as backup_service
from app.services.settings import service as settings_service

router = APIRouter(prefix="/settings", tags=["settings"], dependencies=[AuthDep])


@router.get("/about", response_model=AboutOut)
async def about() -> AboutOut:
    settings = get_settings()
    return AboutOut(name="Forge", version=VERSION, environment=settings.environment)


@router.get("/theme")
async def get_theme(session: SessionDep) -> dict:
    """The theme last chosen in any browser. The browser applies it after
    unlock: the server's copy wins over the browser's own (localStorage),
    which only paints the first frames."""
    config = await settings_service.get_config(session)
    return {"theme": config.theme}


@router.put("/theme")
async def update_theme(body: ThemeIn, session: SessionDep) -> dict:
    config = await settings_service.update_theme(session, body.theme)
    return {"theme": config.theme}


@router.get("/backup", response_model=BackupOut)
async def export_backup(session: SessionDep) -> BackupOut:
    return BackupOut(**await backup_service.export_backup(session))


@router.post("/backup/import")
async def import_backup(body: BackupImportIn, session: SessionDep) -> dict:
    # exclude_unset: a settings key the bundle leaves out is left alone.
    bundle = body.model_dump(exclude_unset=True)
    return await backup_service.import_backup(session, bundle)


async def _retention_out(session) -> AgentEventRetentionOut:
    stored = await settings_service.stored_agent_event_retention_days(session)
    default = get_settings().agent_event_retention_days
    return AgentEventRetentionOut(
        days=default if stored is None else stored,
        stored_days=stored,
        default_days=default,
        max_days=MAX_AGENT_EVENT_RETENTION_DAYS,
    )


@router.get("/agent-event-retention", response_model=AgentEventRetentionOut)
async def get_agent_event_retention(session: SessionDep) -> AgentEventRetentionOut:
    """How long Agent Sessions timeline events are kept. A value saved here
    overrides FORGE_AGENT_EVENT_RETENTION_DAYS; the hourly prune reads it
    each time it runs."""
    return await _retention_out(session)


@router.put(
    "/agent-event-retention",
    response_model=AgentEventRetentionOut,
    dependencies=[SameOriginDep],
)
async def update_agent_event_retention(
    body: AgentEventRetentionIn, session: SessionDep
) -> AgentEventRetentionOut:
    """Saves the retention (``null`` goes back to the env default). The next
    hourly prune uses it; nothing is deleted at once."""
    await settings_service.set_agent_event_retention_days(session, body.days)
    return await _retention_out(session)
