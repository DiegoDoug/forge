from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, Field, StrictInt

from app.core.config import MAX_AGENT_EVENT_RETENTION_DAYS


class ThemeIn(BaseModel):
    theme: str


class AboutOut(BaseModel):
    name: str
    version: str
    environment: str


class BackupOut(BaseModel):
    version: int
    exported_at: str
    folders: list[dict[str, Any]]
    tags: list[dict[str, Any]]
    secrets: list[dict[str, Any]]
    notes: list[dict[str, Any]]


class BackupImportIn(BaseModel):
    version: int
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
