from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel


class TrashItemType(str, Enum):
    note = "note"
    document = "document"


class TrashItemOut(BaseModel):
    type: TrashItemType
    id: str
    title: str
    excerpt: str
    project_id: str | None
    deleted_at: datetime
    purge_at: datetime
    deleted_by_token_id: str | None
    deleted_by_token_name: str | None


class TrashListOut(BaseModel):
    items: list[TrashItemOut]
    retention_days: int


class TrashRestoreOut(BaseModel):
    type: TrashItemType
    id: str
    title: str
