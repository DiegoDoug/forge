from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.config import MAX_AGENT_EVENT_RETENTION_DAYS, get_settings
from app.core.errors import ConflictError, UnauthorizedError
from app.core.security import hash_master_password, verify_master_password
from app.models.app_config import AppConfig
from app.models.base import utcnow


async def get_config(session: AsyncSession) -> AppConfig:
    result = await session.execute(select(AppConfig).where(AppConfig.id == 1))
    config = result.scalar_one_or_none()
    if config is None:
        config = AppConfig(id=1)
        session.add(config)
        await session.commit()
        await session.refresh(config)
    return config


async def is_setup_complete(session: AsyncSession) -> bool:
    config = await get_config(session)
    return config.master_password_hash is not None


async def complete_setup(session: AsyncSession, master_password: str) -> AppConfig:
    config = await get_config(session)
    if config.master_password_hash is not None:
        raise ConflictError("Setup has already been completed")
    config.master_password_hash = hash_master_password(master_password)
    config.setup_completed_at = utcnow()
    session.add(config)
    await session.commit()
    await session.refresh(config)
    return config


async def verify_unlock(session: AsyncSession, master_password: str) -> AppConfig:
    config = await get_config(session)
    if config.master_password_hash is None or not verify_master_password(master_password, config.master_password_hash):
        raise UnauthorizedError("Incorrect master password")
    return config


async def change_master_password(session: AsyncSession, current_password: str, new_password: str) -> AppConfig:
    config = await verify_unlock(session, current_password)
    config.master_password_hash = hash_master_password(new_password)
    session.add(config)
    await session.commit()
    await session.refresh(config)
    return config


async def update_theme(session: AsyncSession, theme: str) -> AppConfig:
    config = await get_config(session)
    config.theme = theme
    session.add(config)
    await session.commit()
    await session.refresh(config)
    return config


async def stored_agent_event_retention_days(session: AsyncSession) -> int | None:
    """The retention saved in Settings, or None when none is (the env default
    applies). Read-only: the sweeper calls this hourly and must not create
    the app_config row."""
    result = await session.execute(select(AppConfig.agent_event_retention_days).where(AppConfig.id == 1))
    return result.scalar_one_or_none()


async def agent_event_retention_days(session: AsyncSession) -> int:
    """How many days agent timeline events are kept (0 = forever): the value
    saved in Settings, else ``FORGE_AGENT_EVENT_RETENTION_DAYS``."""
    stored = await stored_agent_event_retention_days(session)
    return get_settings().agent_event_retention_days if stored is None else stored


async def set_agent_event_retention_days(session: AsyncSession, days: int | None) -> AppConfig:
    """Saves the retention (None clears it, so the env default applies
    again). The route's schema refuses bad values with a 422 first."""
    if days is not None and (isinstance(days, bool) or not 0 <= days <= MAX_AGENT_EVENT_RETENTION_DAYS):
        raise ValueError(f"retention must be 0 to {MAX_AGENT_EVENT_RETENTION_DAYS} days, or None")
    config = await get_config(session)
    config.agent_event_retention_days = days
    session.add(config)
    await session.commit()
    await session.refresh(config)
    return config
