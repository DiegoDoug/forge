from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import AuthDep, SameOriginDep, SessionDep
from app.services import demo as demo_service

router = APIRouter(prefix="/demo", tags=["demo"], dependencies=[SameOriginDep, AuthDep])


class DemoCountsOut(BaseModel):
    secrets: int
    notes: int
    documents: int


class DemoStatusOut(BaseModel):
    # "Load demo data" is offered only while this is true.
    can_load: bool
    # Items tagged `demo` right now (what "Remove demo data" deletes).
    loaded: DemoCountsOut


def _counts(counts: demo_service.DemoCounts) -> DemoCountsOut:
    return DemoCountsOut(secrets=counts.secrets, notes=counts.notes, documents=counts.documents)


@router.get("", response_model=DemoStatusOut)
async def demo_status(session: SessionDep) -> DemoStatusOut:
    return DemoStatusOut(
        can_load=await demo_service.is_empty(session),
        loaded=_counts(await demo_service.demo_counts(session)),
    )


@router.post("/load", response_model=DemoCountsOut, status_code=201)
async def load_demo(session: SessionDep) -> DemoCountsOut:
    return _counts(await demo_service.load(session))


@router.delete("", response_model=DemoCountsOut)
async def remove_demo(session: SessionDep) -> DemoCountsOut:
    return _counts(await demo_service.remove(session))
