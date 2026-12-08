"""forge_get_document, forge_create_document, forge_update_document,
forge_delete_document (06_API.md SS1-2). Identical shape to notes.py's
trio, substituting services/documents/service.py. ``content`` is HTML
(the rich-text editor's storage format), not Markdown - stated in each
tool's docstring since that's what an LLM caller needs told, not just
documented in 06_API.md."""

from __future__ import annotations

from mcp.server.mcpserver import Context, MCPServer
from pydantic import StrictBool

from app.core.errors import AppError
from app.mcp.auth import require_scope
from app.mcp.tools._common import (
    check_item_project,
    current_scope,
    filtered_update_kwargs,
    project_for_call,
    rate_limited_delete,
    record_bound_event,
    tool_session,
    validate_project_id,
)
from app.schemas.documents import DocumentCreateIn, DocumentOut, DocumentUpdateIn
from app.services.documents import service as documents_service
from app.services.knowledge import service as knowledge_service


def register(server: MCPServer) -> None:
    @server.tool(name="forge_get_document", description="Get the full content of one document by id.")
    async def forge_get_document(ctx: Context, document_id: str) -> DocumentOut:
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_scope(scope, "forge:read")
            document = await documents_service.get_document(session, document_id)
            # Bound tokens: documents outside the token's project, unscoped
            # ones included, are not found (Invariant 4).
            check_item_project(scope, document.project_id, "Document not found")
            return DocumentOut.model_validate(document)

    @server.tool(
        name="forge_create_document",
        description=(
            "Create a document, optionally scoped to a project. content must be "
            "valid HTML (the Documents editor's storage format) - not Markdown. "
            "Plain text is also valid HTML (no markup required), but Markdown "
            "syntax will render literally, not formatted. With a project-bound "
            "token the document is always created in the token's project; "
            "another project_id is refused (wrong_project)."
        ),
    )
    async def forge_create_document(
        ctx: Context,
        title: str,
        content: str | None = None,
        project_id: str | None = None,
    ) -> DocumentOut:
        """content must be valid HTML (the Documents editor's storage
        format) - not Markdown. Plain text is also valid HTML (no markup
        required), but Markdown syntax will render literally, not formatted."""
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_scope(scope, "forge:write")
            project_id = project_for_call(scope, project_id)
            await validate_project_id(session, project_id)
            data = DocumentCreateIn(**filtered_update_kwargs(title=title, content=content, project_id=project_id))
            document = await documents_service.create_document(session, data, source="mcp")
            out = DocumentOut.model_validate(document)
            await record_bound_event(
                session, scope, "document_created", ref_type="document", ref_id=out.id, ref_title=out.title or "Untitled"
            )
            return out

    @server.tool(
        name="forge_update_document",
        description=(
            "Partially update a document - only the fields you supply change, "
            "everything else is left untouched. content, if supplied, must be "
            "valid HTML, not Markdown (see forge_create_document). With a "
            "project-bound token only documents in the token's project can be "
            "updated (others are reported as not found) and project_id can't "
            "move a document to another project."
        ),
    )
    async def forge_update_document(
        ctx: Context,
        document_id: str,
        title: str | None = None,
        content: str | None = None,
        project_id: str | None = None,
        pinned: bool | None = None,
    ) -> DocumentOut:
        """content, if supplied, must be valid HTML - see forge_create_document."""
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_scope(scope, "forge:write")
            if scope.project_id is not None:
                # Bound: only items in the token's project, and no moving
                # them out of it.
                existing = await documents_service.get_document(session, document_id)
                check_item_project(scope, existing.project_id, "Document not found")
                project_for_call(scope, project_id)
            await validate_project_id(session, project_id)
            data = DocumentUpdateIn(
                **filtered_update_kwargs(title=title, content=content, project_id=project_id, pinned=pinned)
            )
            document = await documents_service.update_document(session, document_id, data)
            out = DocumentOut.model_validate(document)
            if data.model_fields_set:  # an update that supplied nothing changed nothing
                await record_bound_event(
                    session,
                    scope,
                    "document_updated",
                    ref_type="document",
                    ref_id=out.id,
                    ref_title=out.title or "Untitled",
                )
            return out

    @server.tool(
        name="forge_delete_document",
        description=(
            "Delete a document. With a project-bound token the document goes "
            "to the Forge trash, where the user can restore it for 30 days; "
            "with an unbound token it is deleted permanently. Requires confirm: true (a literal boolean, never inferred from "
            "conversation) or the call fails validation and nothing is deleted. "
            "With a project-bound token only documents in the token's project "
            "can be deleted (needs forge:delete); others are reported as not found. "
            "Each token can delete at most 10 notes or documents per minute; past "
            "that the call fails with [delete_rate_limited] and nothing is deleted."
        ),
    )
    async def forge_delete_document(ctx: Context, document_id: str, confirm: StrictBool) -> dict:
        # StrictBool is load-bearing - see forge_delete_note's identical
        # comment in notes.py for why a plain `bool` silently accepted
        # "true"/"1"/1 as authorization (Milestone 2 Agentic Review BLOCKER).
        if confirm is not True:
            raise AppError(
                "Deletion requires confirm: true in the structured tool call - "
                "it is never inferred from conversation context",
                status_code=422,
                code="validation_error",
            )
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_scope(scope, "forge:delete")
            existing = await documents_service.get_document(session, document_id)
            check_item_project(scope, existing.project_id, "Document not found")
            title = existing.title or "Untitled"
            async with rate_limited_delete(session, scope, "document", document_id, title):
                if scope.project_id is not None:
                    # Bound tokens: to the trash (see forge_delete_note).
                    await documents_service.trash_document(session, document_id, token_id=scope.token_id)
                else:
                    await knowledge_service.purge_links_for(session, "document", document_id)
                    await documents_service.delete_document(session, document_id, source="mcp")
            await record_bound_event(
                session, scope, "document_deleted", ref_type="document", ref_id=document_id, ref_title=title
            )
            return {"deleted": True, "id": document_id}
