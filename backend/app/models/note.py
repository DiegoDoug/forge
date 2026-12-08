from __future__ import annotations

from datetime import datetime

from sqlmodel import Field, SQLModel

from .base import new_id, utcnow


class Note(SQLModel, table=True):
    __tablename__ = "notes"

    id: str = Field(default_factory=new_id, primary_key=True)
    title: str = Field(default="", max_length=200)
    content: str = Field(default="")  # markdown
    color: str = Field(default="#fde68a", max_length=20)
    project_id: str | None = Field(default=None, foreign_key="projects.id", index=True)

    pos_x: float = Field(default=0)
    pos_y: float = Field(default=0)
    width: float = Field(default=280)
    height: float = Field(default=220)
    z_index: int = Field(default=0)

    pinned: bool = Field(default=False, index=True)
    archived: bool = Field(default=False, index=True)

    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow, index=True)

    # Trash (0014): set when the note is deleted (browser or any MCP token). A
    # trashed note is hidden from every list, search and get until it is
    # restored or purged (services/trash).
    deleted_at: datetime | None = Field(default=None, index=True)
    deleted_by_token_id: str | None = Field(default=None, max_length=64)
