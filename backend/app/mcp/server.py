"""MCP server bootstrap (Phase 11, Milestone 1). Builds the Streamable HTTP
ASGI app and mounts it inside the existing FastAPI process at /mcp,
iff FORGE_MCP_ENABLED is true (01_SPEC.md SS1, SS3; ADR-0018).

Zero tools/resources are registered in Milestone 1 - see IMPLEMENT.md.
Milestone 2 registers the first tools via ``server.tool()``/
``server.add_tool()`` on the MCPServer this module builds.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, status
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import (
    MCPServerError,
    ResourceError,
    ResourceNotFoundError,
    ToolError,
    UnexpectedResourceError,
    UnexpectedToolError,
)
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette

from app.core.config import get_settings
from app.core.errors import AppError, NotFoundError
from app.core.version import VERSION
from app.mcp import resources as resources_module
from app.mcp.auth import McpBearerAuthMiddleware
from app.mcp.tools import agent as agent_tools
from app.mcp.tools import documents as documents_tools
from app.mcp.tools import knowledge as knowledge_tools
from app.mcp.tools import memory as memory_tools
from app.mcp.tools import notes as notes_tools
from app.mcp.tools import projects as projects_tools
from app.mcp.tools import search as search_tools
from app.mcp.tools._common import token_context_from_headers, tool_session
from app.services.agent_sessions import service as agent_sessions
from app.services.mcp.tokens import McpTokenContext

MCP_MOUNT_PATH = "/mcp"

_INSTRUCTIONS = (
    "Forge is a self-hosted personal knowledge base (Notes, Documents, "
    "Projects, Knowledge Hub). Tools: forge_get/create/update/delete_note, "
    "the same four for documents, forge_list/get/create/update_project "
    "(no project delete), forge_search/forge_context for retrieval, "
    "forge_link_items/forge_unlink_items for the knowledge graph, and "
    "forge_capture_decision/forge_capture_session for persisting memory "
    "across sessions (both are Notes tagged ai-decision/ai-session - find "
    "them again later via forge_search/forge_context, no special tool "
    "needed). Resources: forge://projects (list), forge://projects/{id} "
    "(detail). Deletes require confirm: true and go to the Forge trash "
    "(the user can restore them for 30 days). Secrets/Settings/Crypto are never reachable through this "
    "server. A project-bound token (Agent Sessions) works only inside its "
    "project and gets a smaller tool set: forge_start_session, "
    "project-scoped search/context/memory, note/document create/"
    "update/delete and linking inside its project, its own project's "
    "name/description/color (no archive, no new projects) and, with forge:secrets, "
    "the secret-grant tools (forge_list_grantable_secrets -> "
    "forge_request_secret -> forge_grant_status)."
)

# Tools removed from Forge. For one release a call to one of them gets an
# error that says so (``tool_removed:``), checked first in
# ``ForgeMCPServer.call_tool``: the bound-token allowlist below would
# otherwise answer tool_not_allowed. Nothing is registered under these names,
# so tools/list omits them. Prompt Studio left the UI in the front-door M1
# (docs/designs/forge-front-door.md); its prompts stay in the database.
RETIRED_TOOLS: Mapping[str, str] = {
    "forge_list_prompts": "the Forge prompt tools were removed and prompts are no longer exposed",
    "forge_get_prompt": "the Forge prompt tools were removed and prompts are no longer exposed",
}

# The new tools only a project-bound token can use. tools/list leaves them out
# for unbound tokens, whose tool list stays exactly as before v1 (D10); an
# unbound token calling one still gets bound_token_required.
AGENT_SESSION_TOOLS: frozenset[str] = frozenset(
    {
        "forge_start_session",
        "forge_list_grantable_secrets",
        "forge_request_secret",
        "forge_grant_status",
        "forge_http_call",
    }
)

# Agent Sessions v1, Invariant 4 (eng review D2, D17): the fail-closed
# allowlist for project-bound tokens. ``ForgeMCPServer.call_tool`` refuses
# every other tool for a bound token, so a tool registered later stays
# refused until it is added here with its project filter and a test
# (tests/test_mcp_bound_tokens.py iterates every registered tool).
BOUND_TOKEN_TOOLS: frozenset[str] = AGENT_SESSION_TOOLS | frozenset(
    {
        # Existing tools, filtered to the token's project for bound tokens.
        "forge_capture_decision",
        "forge_capture_session",
        "forge_search",
        "forge_context",
        "forge_get_note",
        "forge_get_document",
        "forge_get_project",
        # Writes, re-added with a project filter and a timeline event each
        # (docs/designs/agent-tools-and-retention.md).
        "forge_create_note",
        "forge_update_note",
        "forge_delete_note",
        "forge_create_document",
        "forge_update_document",
        "forge_delete_document",
        "forge_link_items",
        "forge_unlink_items",
        "forge_list_projects",
        "forge_update_project",
    }
)

# Static resources a project-bound token may not read (Invariant 4): refused
# in read_resource and hidden from resources/list. forge://projects/{id} is a
# template whose handler limits a bound token to its own project.
BOUND_TOKEN_HIDDEN_RESOURCES: frozenset[str] = frozenset({"forge://projects"})


class ToolNotAllowedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "This tool is not available to project-bound tokens",
            status_code=status.HTTP_403_FORBIDDEN,
            code="tool_not_allowed",
        )


class ResourceNotAllowedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "This resource is not available to project-bound tokens",
            status_code=status.HTTP_403_FORBIDDEN,
            code="resource_not_allowed",
        )


def _app_error_cause(exc: BaseException) -> AppError | None:
    """The AppError a masked SDK error was raised from, if any.

    Nested tool or resource calls add one SDK wrapper per level, so the walk
    follows the __cause__ chain - but only through the SDK's own errors. An
    AppError under any other exception (``raise RuntimeError(...) from err``)
    is part of a real crash: it stays masked and logged, as REST returns a 500.
    """
    seen: BaseException | None = exc.__cause__
    while seen is not None:
        if isinstance(seen, AppError):
            return seen
        if not isinstance(seen, MCPServerError):
            return None
        seen = seen.__cause__
    return None


def _context_headers(context: Any) -> Mapping[str, str] | None:
    """Request headers of a tool/resource Context; None outside a request
    (a direct call, as in test_mcp_error_mapping.py)."""
    if context is None:
        return None
    try:
        return context.headers
    except ValueError:
        return None


def _tool_error(name: str, cause: AppError) -> ToolError:
    # "[code] " lets an agent branch on the error (grant_expired, agent_paused,
    # destination_blocked, ...) without parsing prose (eng review D18).
    return ToolError(f"Error executing tool {name}: [{cause.code}] {cause.message}")


def _resource_error(uri: Any, cause: AppError) -> ResourceError:
    # NotFoundError -> ResourceNotFoundError so the client gets -32602
    # (invalid params), as for any unknown URI, not -32603.
    error = ResourceNotFoundError if isinstance(cause, NotFoundError) else ResourceError
    return error(f"Error reading resource {uri}: {cause.message}")


async def _touch_bound_session(scope: McpTokenContext) -> None:
    """Creates or reuses the bound token's live session before an allowed
    tool or resource runs, so a paused token is refused with agent_paused on
    every call (MCP surface v1, eng review D27). Read-only when the session
    was seen in the last 30 seconds."""
    async with tool_session() as db:
        await agent_sessions.touch_session(db, scope.token_id)


class ForgeMCPServer(MCPServer):
    """MCPServer that reports Forge's own domain errors to the client and
    enforces the project-bound token rules.

    Since mcp 2.x the SDK masks every exception other than its own
    ToolError/ResourceError as a crash: the client sees only "Error executing
    tool <name>". Forge's tools and resources raise AppError subclasses on
    purpose (validation, not found, missing scope) with messages written for
    the caller - the same ones the REST API returns - so they are re-raised
    here as the SDK's anticipated errors, message kept. Anything that is not an
    AppError stays masked and is still logged as a crash by the SDK.

    Project-bound tokens (Agent Sessions v1, Invariant 4): ``call_tool`` holds
    the one allowlist check (eng review D2, D17), ``read_resource`` refuses
    the static ``forge://projects`` resource, and the list handlers hide what
    a token cannot use. ``McpBearerAuthMiddleware`` is unchanged: each hook
    re-derives the token context from the request's Authorization header, as
    every tool does. Unbound tokens pass through these hooks unchanged.
    """

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        if name in RETIRED_TOOLS:
            raise ToolError(f"tool_removed: {name}: {RETIRED_TOOLS[name]}")
        try:
            scope = await token_context_from_headers(_context_headers(context))
            if scope is not None and scope.is_bound:
                if name not in BOUND_TOKEN_TOOLS:
                    raise ToolNotAllowedError()
                await _touch_bound_session(scope)
            return await super().call_tool(name, arguments, context)
        except AppError as exc:
            # Raised by the bound-token checks above, before the tool runs.
            raise _tool_error(name, exc) from exc
        except UnexpectedToolError as exc:
            cause = _app_error_cause(exc)
            if cause is None:
                raise
            raise _tool_error(name, cause) from cause

    async def read_resource(self, uri: Any, context: Any = None) -> Any:
        try:
            scope = await token_context_from_headers(_context_headers(context))
            if scope is not None and scope.is_bound:
                if str(uri) in BOUND_TOKEN_HIDDEN_RESOURCES:
                    raise ResourceNotAllowedError()
                await _touch_bound_session(scope)
            return await super().read_resource(uri, context)
        except AppError as exc:
            raise _resource_error(uri, exc) from exc
        except UnexpectedResourceError as exc:
            cause = _app_error_cause(exc)
            if cause is None:
                raise
            raise _resource_error(uri, cause) from cause

    # The SDK's list_tools()/list_resources() take no request context, so the
    # per-token filtering sits in the request handlers that call them (eng
    # review D17 expected list_resources to see the context; in this SDK
    # version only the handler does). Both call the SDK's own handler and
    # only drop entries from its result. These are private SDK methods: mcp
    # is pinned to one minor in requirements.txt, and
    # tests/test_mcp_list_filter_guard.py fails if the SDK stops calling them.

    async def _handle_list_tools(self, ctx: Any, params: Any) -> Any:
        result = await super()._handle_list_tools(ctx, params)
        scope = await token_context_from_headers(getattr(ctx.request, "headers", None))
        if scope is not None and scope.is_bound:
            visible = [t for t in result.tools if t.name in BOUND_TOKEN_TOOLS]
        else:
            visible = [t for t in result.tools if t.name not in AGENT_SESSION_TOOLS]
        return result.model_copy(update={"tools": visible})

    async def _handle_list_resources(self, ctx: Any, params: Any) -> Any:
        result = await super()._handle_list_resources(ctx, params)
        scope = await token_context_from_headers(getattr(ctx.request, "headers", None))
        if scope is None or not scope.is_bound:
            return result
        visible = [r for r in result.resources if str(r.uri) not in BOUND_TOKEN_HIDDEN_RESOURCES]
        return result.model_copy(update={"resources": visible})


def build_mcp_server() -> MCPServer:
    server = ForgeMCPServer(
        name="forge",
        title="Forge",
        version=VERSION,
        instructions=_INSTRUCTIONS,
    )
    # Flat, explicit registration list (01_SPEC.md SS7) - not a dynamic
    # plugin-discovery system; sufficient at this tool count.
    notes_tools.register(server)
    documents_tools.register(server)
    projects_tools.register(server)
    search_tools.register(server)
    knowledge_tools.register(server)
    memory_tools.register(server)
    agent_tools.register(server)
    resources_module.register(server)
    return server


def build_mcp_asgi_app(server: MCPServer | None = None) -> Starlette:
    """The raw (unauthenticated) Starlette app the MCP SDK builds. Kept
    reachable separately from the authenticated, mountable app so
    main.py's lifespan can chain its `.router.lifespan_context` - a mounted
    sub-app does not automatically receive ASGI lifespan events; the parent
    must enter it explicitly (verified empirically against this SDK version;
    without this chaining the StreamableHTTP session manager never starts
    and every request hangs)."""
    server = server or build_mcp_server()
    return server.streamable_http_app(
        # Mounted at MCP_MOUNT_PATH by the parent app (app.mount), so this
        # app's own internal route path must be "/" - otherwise the
        # effective path would be /mcp/mcp, not /mcp.
        streamable_http_path="/",
        # Plain JSON responses instead of SSE-framed ones for non-streaming
        # requests. Milestone 1 has zero tools and no server-initiated
        # streaming need; this keeps the transport trivially testable with a
        # plain HTTP client while remaining valid Streamable HTTP per the
        # current MCP spec (json_response is a response-framing choice for
        # non-streaming exchanges, not a different transport - streaming
        # responses, if ever needed by a later milestone's tool, still use
        # SSE regardless of this flag).
        json_response=True,
        # DNS-rebinding protection (Host/Origin header allowlisting) is the
        # SDK's default defense for an unauthenticated local dev MCP server
        # reachable from a browser tab via loopback. It doesn't fit Forge's
        # actual deployment model (docs/Deployment.md: LAN IP, Tailscale
        # hostname, or a reverse-proxied domain - never a fixed allowlist of
        # Host headers), and it sits *behind* McpBearerAuthMiddleware in this
        # stack - our own bearer-token check is the real authorization
        # boundary here, not the SDK's Host-header heuristic, and an
        # attacker's webpage cannot produce a valid bearer token regardless
        # of which Host header it sends. Disabling this SDK-level check is a
        # deliberate, documented trade-off, not an oversight - see
        # 01_SPEC.md SS3 and this milestone's Agentic Review notes.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


def build_authenticated_mcp_app() -> tuple[Starlette, McpBearerAuthMiddleware]:
    raw_app = build_mcp_asgi_app()
    return raw_app, McpBearerAuthMiddleware(raw_app)


def mount_mcp_app(app: FastAPI) -> Starlette | None:
    """Mounts the MCP app at MCP_MOUNT_PATH iff FORGE_MCP_ENABLED is true.
    Returns the raw (pre-middleware) Starlette app so main.py's lifespan can
    chain its lifespan context, or None if MCP is disabled - nothing is
    mounted at all in that case, so a disabled instance has no new attack
    surface (01_SPEC.md SS3)."""
    settings = get_settings()
    if not settings.mcp_enabled:
        return None
    raw_app, wrapped = build_authenticated_mcp_app()
    app.mount(MCP_MOUNT_PATH, wrapped)
    return raw_app
