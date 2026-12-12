from __future__ import annotations

import json
import shutil
from pathlib import Path

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.version import VERSION
from app.models.activity import ActivityLog
from app.models.base import utcnow
from app.models.document import Document
from app.models.note import Note
from app.models.workbench import WorkbenchLayout
from app.services.knowledge.service import note_display_title

# M1 (docs/designs/forge-front-door.md): pins are registry IDs. The catalog is
# the three section pins plus every tool in tool_ids.json, a copy of
# frontend/lib/tool-ids.json (the backend image is built from ./backend only;
# tests/test_tool_ids_drift.py fails if the two differ). Every entry is
# available; "available" stays in the response shape for older clients.
SECTION_KEYS: tuple[str, ...] = ("secrets", "notes", "tools")
TOOL_IDS: tuple[str, ...] = tuple(json.loads((Path(__file__).parent / "tool_ids.json").read_text()))
WORKBENCH_TOOL_KEYS: dict[str, dict[str, bool]] = {key: {"available": True} for key in (*SECTION_KEYS, *TOOL_IDS)}

# Keys earlier versions stored, and what each means now. Mapped on read and
# on write so a saved layout and an older open tab both keep working:
# Converter and Developer Toolkit became the Tools page; Documents joined
# Notes in one Notes space (M2); Search, Prompt Studio and Model Playground
# are no longer pinnable (None = drop). Older keys
# (ingest, generators, crypto, utilities) were already dropped on read before
# M1 and are mapped the same way here.
LEGACY_PIN_KEYS: dict[str, str | None] = {
    "converters": "tools",
    "developer_toolkit": "tools",
    "ingest": "tools",
    "generators": "tools",
    "crypto": "tools",
    "utilities": "tools",
    "documents": "notes",
    "search": None,
    "prompt_studio": None,
    "model_playground": None,
}


def normalize_pins(keys: list[str]) -> list[str]:
    """Maps legacy keys, drops retired ones and duplicates, keeps order. Unknown keys pass through."""
    out: list[str] = []
    for key in keys:
        mapped = LEGACY_PIN_KEYS.get(key, key)
        if mapped is not None and mapped not in out:
            out.append(mapped)
    return out


DEFAULT_LAYOUT_PANELS: list[dict[str, object]] = [
    {"type": "pinned_tools", "visible": True},
    {"type": "recent_activity", "visible": True},
    {"type": "quick_actions", "visible": True},
    {"type": "system_status", "visible": True},
    {"type": "recent_notes", "visible": True},
    {"type": "recent_projects", "visible": True},
]

RECENT_ITEMS = 6

DEFAULT_PINNED_TOOLS: list[str] = ["secrets", "notes", "jwt", "json", "base64"]


def _validate_panels(panels: list[dict]) -> None:
    seen: set[str] = set()
    for entry in panels:
        panel_type = entry.get("type") if isinstance(entry, dict) else None
        visible = entry.get("visible") if isinstance(entry, dict) else None
        if not isinstance(panel_type, str) or not panel_type:
            raise AppError(
                "Each panel entry must have a non-empty 'type'",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="validation_error",
            )
        if not isinstance(visible, bool):
            raise AppError(
                "Each panel entry must have a boolean 'visible'",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="validation_error",
            )
        if panel_type in seen:
            raise AppError(
                f"Duplicate panel type: {panel_type}",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="validation_error",
            )
        seen.add(panel_type)


def _validate_pinned_tools(pinned_tools: list[str]) -> None:
    for key in pinned_tools:
        if key not in WORKBENCH_TOOL_KEYS:
            raise AppError(
                f"Unknown pinned tool: {key}",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="validation_error",
            )


async def get_layout(session: AsyncSession) -> WorkbenchLayout:
    result = await session.execute(select(WorkbenchLayout).where(WorkbenchLayout.id == 1))
    layout = result.scalar_one_or_none()
    if layout is None:
        layout = WorkbenchLayout(
            id=1,
            panels=json.dumps(DEFAULT_LAYOUT_PANELS),
            pinned_tools=json.dumps(DEFAULT_PINNED_TOOLS),
        )
        session.add(layout)
        await session.commit()
        await session.refresh(layout)
    return layout


async def update_layout(session: AsyncSession, panels: list[dict], pinned_tools: list[str]) -> WorkbenchLayout:
    _validate_panels(panels)
    pinned_tools = normalize_pins(pinned_tools)
    _validate_pinned_tools(pinned_tools)
    layout = await get_layout(session)
    layout.panels = json.dumps(panels)
    layout.pinned_tools = json.dumps(pinned_tools)
    layout.updated_at = utcnow()
    session.add(layout)
    await session.commit()
    await session.refresh(layout)
    return layout


async def reset_layout(session: AsyncSession) -> WorkbenchLayout:
    layout = await get_layout(session)
    layout.panels = json.dumps(DEFAULT_LAYOUT_PANELS)
    layout.pinned_tools = json.dumps(DEFAULT_PINNED_TOOLS)
    layout.updated_at = utcnow()
    session.add(layout)
    await session.commit()
    await session.refresh(layout)
    return layout


def serialize_layout(layout: WorkbenchLayout) -> dict:
    # Persisted pins are user data written against whatever catalog existed
    # at the time: map legacy keys, and skip any key still unknown rather than
    # indexing WORKBENCH_TOOL_KEYS directly (a KeyError here once took the
    # whole Workbench down; Phase 08 BUG-0001).
    pinned_tool_keys = normalize_pins(json.loads(layout.pinned_tools))
    return {
        "panels": json.loads(layout.panels),
        "pinned_tools": [
            {"key": key, "available": WORKBENCH_TOOL_KEYS[key]["available"]}
            for key in pinned_tool_keys
            if key in WORKBENCH_TOOL_KEYS
        ],
        "tool_catalog": [{"key": key, "available": meta["available"]} for key, meta in WORKBENCH_TOOL_KEYS.items()],
    }


async def get_workbench(session: AsyncSession) -> dict:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(settings.data_dir)
    db_size = settings.database_path.stat().st_size if settings.database_path.exists() else 0

    activity_result = await session.execute(select(ActivityLog).order_by(ActivityLog.created_at.desc()).limit(15))
    notes_result = await session.execute(select(Note).where(Note.archived == False, Note.deleted_at.is_(None)).order_by(Note.updated_at.desc()).limit(RECENT_ITEMS))  # noqa: E712
    documents_result = await session.execute(
        select(Document).where(Document.deleted_at.is_(None)).order_by(Document.updated_at.desc()).limit(RECENT_ITEMS)
    )
    # M2: Home's "Recent notes" covers the whole Notes space, notes and
    # documents together, newest first.
    recent_items = [
        {"type": "note", "id": n.id, "title": note_display_title(n), "color": n.color, "updated_at": n.updated_at}
        for n in notes_result.scalars().all()
    ] + [
        {"type": "document", "id": d.id, "title": d.title or "Untitled", "color": None, "updated_at": d.updated_at}
        for d in documents_result.scalars().all()
    ]
    recent_items.sort(key=lambda item: item["updated_at"], reverse=True)

    layout = await get_layout(session)

    return {
        "layout": serialize_layout(layout),
        "data": {
            "version": VERSION,
            "storage": {
                "database_bytes": db_size,
                "disk_total_bytes": usage.total,
                "disk_used_bytes": usage.used,
                "disk_free_bytes": usage.free,
            },
            "recent_activity": [
                {
                    "id": a.id,
                    "action": a.action,
                    "entity_type": a.entity_type,
                    "entity_id": a.entity_id,
                    "summary": a.summary,
                    "created_at": a.created_at,
                }
                for a in activity_result.scalars().all()
            ],
            "recent_notes": recent_items[:RECENT_ITEMS],
        },
    }
