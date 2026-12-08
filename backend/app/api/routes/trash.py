"""Trash for deleted notes and documents, from the browser or any MCP
token (services/trash). Browser-only, like every /api route: MCP tokens can't
reach it, so an agent can't empty the trash behind the user's back."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import AuthDep, SameOriginDep, SessionDep
from app.schemas.trash import TrashItemOut, TrashItemType, TrashListOut, TrashRestoreOut
from app.services.trash import service

# SameOriginDep: restore and delete-forever take no JSON body (CSRF guard,
# docs/Security.md).
router = APIRouter(prefix="/trash", tags=["trash"], dependencies=[SameOriginDep, AuthDep])


@router.get("", response_model=TrashListOut)
async def list_trash(
    session: SessionDep,
    project_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=service.TRASH_PAGE_MAX)] = service.TRASH_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TrashListOut:
    page = await service.list_trash(session, project_id=project_id, limit=limit, offset=offset)
    return TrashListOut(
        items=[TrashItemOut(**item.__dict__) for item in page.items],
        total=page.total,
        next_offset=page.next_offset,
        retention_days=service.TRASH_RETENTION_DAYS,
    )


@router.post("/{item_type}/{item_id}/restore", response_model=TrashRestoreOut)
async def restore(item_type: TrashItemType, item_id: str, session: SessionDep) -> TrashRestoreOut:
    row = await service.restore(session, item_type.value, item_id)
    return TrashRestoreOut(type=item_type, id=row.id, title=row.title or "Untitled")


@router.delete("/{item_type}/{item_id}", status_code=204)
async def delete_forever(item_type: TrashItemType, item_id: str, session: SessionDep) -> None:
    await service.delete_forever(session, item_type.value, item_id)
