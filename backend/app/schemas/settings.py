from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StrictInt

from app.core.config import MAX_AGENT_EVENT_RETENTION_DAYS


class ThemeIn(BaseModel):
    # app_config.theme's length, so every stored theme fits a backup's settings.
    theme: Annotated[str, Field(min_length=1, max_length=20)]


class AboutOut(BaseModel):
    name: str
    version: str
    environment: str


class BackupSettings(BaseModel):
    """App settings in a backup (version 2). On import only the keys present
    are applied; agent_event_retention_days null means the env default."""

    # Not nullable: an explicit null is a 422 (the default only marks "absent").
    theme: Annotated[str, Field(min_length=1, max_length=20)] = None  # type: ignore[assignment]
    agent_event_retention_days: Annotated[StrictInt, Field(ge=0, le=MAX_AGENT_EVENT_RETENTION_DAYS)] | None = None


class BackupOut(BaseModel):
    version: int
    exported_at: str
    # What the export had to leave out, in words for the user; ignored on import.
    warnings: list[str] = []
    # Plain dict on the way out: an export never fails on a stored value.
    settings: dict[str, Any]
    folders: list[dict[str, Any]]
    tags: list[dict[str, Any]]
    secrets: list[dict[str, Any]]
    notes: list[dict[str, Any]]


class BackupImportIn(BaseModel):
    version: Literal[1, 2]  # 1: no settings
    settings: BackupSettings | None = None
    folders: list[dict[str, Any]] = []
    tags: list[dict[str, Any]] = []
    secrets: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []


class AgentEventRetentionIn(BaseModel):
    """``days``: a whole number from 0 (keep every event) to
    MAX_AGENT_EVENT_RETENTION_DAYS, or null to go back to the
    FORGE_AGENT_EVENT_RETENTION_DAYS default. Required, so an empty body
    can't clear it by accident."""

    days: Annotated[StrictInt, Field(ge=0, le=MAX_AGENT_EVENT_RETENTION_DAYS)] | None


class AgentEventRetentionOut(BaseModel):
    days: int  # in effect: stored_days, else default_days
    stored_days: int | None  # saved in Settings; null = the env default applies
    default_days: int  # FORGE_AGENT_EVENT_RETENTION_DAYS (90 when unset)
    max_days: int
