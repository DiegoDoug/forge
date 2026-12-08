"""forge_link_items, forge_unlink_items (06_API.md SS3). Both call
services/knowledge/service.py directly - the one documented, narrow
exception to "every tool calls its own domain's service" (see
test_mcp_tools_static_checks.py's _FORBIDDEN_IMPORTS comment), since linking
is inherently cross-item and knowledge_service already owns that logic for
the REST API too."""

from __future__ import annotations

from mcp.server.mcpserver import Context, MCPServer

from app.core.errors import AppError, NotFoundError
from app.mcp.auth import require_scope
from app.mcp.tools._common import check_item_project, current_scope, record_bound_event, tool_session
from app.services.mcp.tokens import McpTokenContext
from app.services.knowledge import service as knowledge_service

_VALID_ITEM_TYPES = {"note", "document"}
_NOT_FOUND = {"note": "Note not found", "document": "Document not found"}


async def _check_bound_item(session, scope: McpTokenContext, item_type: str, item_id: str) -> None:
    """Bound tokens: an item outside the token's project is "not found"."""
    if scope.project_id is None:
        return
    project_id = await knowledge_service.item_project_id(session, item_type, item_id)
    # A missing item gets the same error as an outside one, in the same
    # order, so the error never tells which outside ids exist.
    check_item_project(scope, None if project_id is knowledge_service.MISSING else project_id, _NOT_FOUND[item_type])


async def _check_bound_link(session, scope: McpTokenContext, link_id: str) -> None:
    """Bound tokens may remove a link when at least one end still exists and
    every end that exists is in the token's project. Anything else is "Link
    not found", exactly as for an unknown id."""
    if scope.project_id is None:
        return
    link = await knowledge_service.get_link(session, link_id)
    ends = [
        await knowledge_service.item_project_id(session, link.source_type, link.source_id, include_trashed=True),
        await knowledge_service.item_project_id(session, link.target_type, link.target_id, include_trashed=True),
    ]
    existing = [p for p in ends if p is not knowledge_service.MISSING]
    if not existing or any(p != scope.project_id for p in existing):
        raise NotFoundError("Link not found")


def register(server: MCPServer) -> None:
    @server.tool(
        name="forge_link_items",
        description=(
            "Create an explicit link between two notes/documents (any combination). "
            "Linking is undirected in the product - source/target only distinguish "
            "which item you're linking from. Re-linking an already-linked pair (in "
            "either direction) returns the existing link, not an error. With a "
            "project-bound token both items must be in the token's project; an "
            "item outside it is reported as not found."
        ),
    )
    async def forge_link_items(
        ctx: Context, source_type: str, source_id: str, target_type: str, target_id: str
    ) -> dict:
        if source_type not in _VALID_ITEM_TYPES or target_type not in _VALID_ITEM_TYPES:
            raise AppError(
                "source_type/target_type must be 'note' or 'document'", status_code=422, code="validation_error"
            )
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_scope(scope, "forge:write")
            await _check_bound_item(session, scope, source_type, source_id)
            await _check_bound_item(session, scope, target_type, target_id)
            created = True
            try:
                link = await knowledge_service.create_link(session, source_type, source_id, target_type, target_id)
            except AppError as exc:
                if exc.code != "knowledge_link_duplicate":
                    raise
                # Corrected per re-reading the actual service behavior
                # (06_API.md/07_TESTING.md SS2 require "relinking an
                # already-linked pair returns the existing link," but
                # create_link's real implementation raises a 409 to protect
                # the unique constraint - that error is for the REST API's
                # own duplicate-prevention UX, not this tool's documented
                # idempotency contract). Fetch and return the existing link
                # instead of propagating the error.
                existing = await knowledge_service.list_links(session, source_type, source_id)
                link = next(v for v in existing if v.other_type == target_type and v.other_id == target_id)
                created = False
            if created:
                # Re-linking an existing pair changes nothing, so it records nothing.
                await record_bound_event(session, scope, "items_linked", ref_type="link", ref_id=link.link_id)
            return {
                "id": link.link_id,
                "source_type": source_type,
                "source_id": source_id,
                "target_type": link.other_type,
                "target_id": link.other_id,
                "created_at": link.created_at,
            }

    @server.tool(
        name="forge_unlink_items",
        description=(
            "Remove a link by its id (from forge_link_items/forge_context). Does not "
            "delete the linked items themselves. With a project-bound token, a link "
            "that reaches outside the token's project is reported as not found."
        ),
    )
    async def forge_unlink_items(ctx: Context, link_id: str) -> dict:
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_scope(scope, "forge:write")
            await _check_bound_link(session, scope, link_id)
            await knowledge_service.delete_link(session, link_id)
            await record_bound_event(session, scope, "items_unlinked", ref_type="link", ref_id=link_id)
            return {"unlinked": True, "id": link_id}
