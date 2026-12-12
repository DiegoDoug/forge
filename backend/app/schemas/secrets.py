from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.secrets import SecretType


class SecretMetadata(BaseModel):
    username: str | None = None
    url: str | None = None
    notes: str | None = None


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    parent_id: str | None = None


class FolderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    parent_id: str | None
    created_at: datetime


class TagIn(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    color: str = Field(default="#6366f1", max_length=20)


class TagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    color: str


class SecretCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    type: SecretType = SecretType.other
    value: str
    folder_id: str | None = None
    project_id: str | None = None
    tag_ids: list[str] = Field(default_factory=list)
    metadata: SecretMetadata = Field(default_factory=SecretMetadata)
    favorite: bool = False


class SecretMatchItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    value: str


class SecretMatchIn(BaseModel):
    """Names (and values) about to be saved: a paste moved to the vault or a
    `.env` import checks for an existing secret before creating one."""

    items: list[SecretMatchItemIn] = Field(max_length=500)


class SecretMatchOut(BaseModel):
    name: str
    # The existing secret with this name (the one holding the same value, if any).
    secret_id: str | None
    # True when that secret's stored value equals the given value.
    value_matches: bool


class SecretUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    type: SecretType | None = None
    value: str | None = None
    folder_id: str | None = None
    project_id: str | None = None
    tag_ids: list[str] | None = None
    metadata: SecretMetadata | None = None
    favorite: bool | None = None


class SecretSummaryOut(BaseModel):
    id: str
    name: str
    type: SecretType
    folder_id: str | None
    project_id: str | None
    tags: list[TagOut]
    favorite: bool
    # Whether agents may ask for it (Agent Sessions); never the settings.
    agent_enabled: bool = False
    created_at: datetime
    updated_at: datetime


class SecretDetailOut(SecretSummaryOut):
    value: str | None = None
    metadata: SecretMetadata


class SecretVersionOut(BaseModel):
    id: str
    created_at: datetime


class SecretVersionValueOut(BaseModel):
    id: str
    value: str
    created_at: datetime


class AgentAccessIn(BaseModel):
    """Per-secret agent access, set only by the user (Agent Sessions v1).
    Validation of hosts, the auth style and the 16-character rule happens in
    ``services.secrets.service.set_agent_access``."""

    enabled: bool = False
    allowed_hosts: list[str] = Field(default_factory=list, max_length=20)
    auth_style: Literal["bearer", "header", "basic"] | None = None
    auth_header: str | None = Field(default=None, max_length=100)
    basic_role: Literal["username", "password"] | None = None
    basic_username: str | None = Field(default=None, max_length=200)


class AgentAccessOut(BaseModel):
    # Why agent access can't be turned on (no project, value too short), or None.
    unavailable_reason: str | None = None
    enabled: bool
    allowed_hosts: list[str]
    auth_style: str | None
    auth_header: str | None
    basic_role: str | None
    basic_username: str | None
