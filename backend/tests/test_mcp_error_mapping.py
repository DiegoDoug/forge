"""ForgeMCPServer's error mapping (app/mcp/server.py).

Since mcp 2.1 the SDK masks any tool/resource exception other than its own
ToolError/ResourceError: the client sees only "Error executing tool <name>".
Forge maps its AppError subclasses back to the SDK's anticipated errors so
their caller-facing messages reach the client, while real crashes stay
masked. These tests call the server directly (no HTTP) so each contract is
pinned without the full app; the end-to-end paths are covered by the
test_mcp_tools_*.py and test_mcp_authz_matrix.py suites.
"""

from __future__ import annotations

import pytest
from mcp.server.mcpserver.exceptions import (
    ResourceError,
    ResourceNotFoundError,
    ToolError,
    UnexpectedResourceError,
    UnexpectedToolError,
)

from app.core.errors import AppError, ForbiddenError, NotFoundError
from app.mcp.server import ForgeMCPServer


def _server() -> ForgeMCPServer:
    server = ForgeMCPServer(name="forge-test")

    @server.tool(name="raises_app_error")
    async def raises_app_error() -> str:
        raise AppError("query must be 1-200 characters", status_code=422, code="validation_error")

    @server.tool(name="raises_forbidden")
    async def raises_forbidden() -> str:
        raise ForbiddenError("MCP token lacks required scope: forge:write")

    @server.tool(name="wrapped_app_error")
    async def wrapped_app_error() -> str:
        # A nested resource read that bypassed the mapping: the SDK stacks its
        # outer UnexpectedToolError on the inner UnexpectedResourceError, which
        # carries the AppError (mcp tools/base.py, nested-call branch).
        try:
            raise NotFoundError("Note not found")
        except NotFoundError as exc:
            raise UnexpectedResourceError("Error reading resource forge://notes/x") from exc

    @server.tool(name="crash_from_app_error")
    async def crash_from_app_error() -> str:
        try:
            raise NotFoundError("Note not found")
        except NotFoundError as exc:
            raise RuntimeError("secret internal detail: lookup failed") from exc

    @server.resource("forge://forbidden")
    async def forbidden() -> str:
        raise ForbiddenError("MCP token lacks required scope: forge:read")

    @server.tool(name="crashes")
    async def crashes() -> str:
        raise RuntimeError("secret internal detail: SELECT * FROM notes")

    @server.resource("forge://missing")
    async def missing() -> str:
        raise NotFoundError("Project not found")

    @server.resource("forge://broken")
    async def broken() -> str:
        raise RuntimeError("secret internal detail")

    return server


@pytest.mark.parametrize(
    ("tool", "message"),
    [
        ("raises_app_error", "[validation_error] query must be 1-200 characters"),
        ("raises_forbidden", "[forbidden] MCP token lacks required scope: forge:write"),
    ],
)
async def test_app_errors_reach_the_client_as_tool_errors(tool, message):
    with pytest.raises(ToolError) as info:
        await _server().call_tool(tool, {})
    assert not isinstance(info.value, UnexpectedToolError)
    assert str(info.value) == f"Error executing tool {tool}: {message}"
    assert isinstance(info.value.__cause__, AppError)


async def test_crashes_stay_masked():
    with pytest.raises(UnexpectedToolError) as info:
        await _server().call_tool("crashes", {})
    assert str(info.value) == "Error executing tool crashes"
    assert "secret" not in str(info.value)


async def test_resource_app_error_keeps_its_message():
    with pytest.raises(ResourceError) as info:
        await _server().read_resource("forge://missing")
    assert not isinstance(info.value, UnexpectedResourceError)
    assert str(info.value) == "Error reading resource forge://missing: Project not found"


# Value: protects=resource AppError -> SDK error type, which picks the JSON-RPC code (NotFound -> -32602, others -> -32603); fails_when=NotFoundError maps to plain ResourceError or every AppError maps to not-found; why_new=message tests pass with either type; seam=none; no_claim=wire code (SDK maps type to code)
@pytest.mark.parametrize(
    ("uri", "not_found"),
    [("forge://missing", True), ("forge://forbidden", False)],
)
async def test_resource_app_error_type_sets_the_error_code(uri, not_found):
    with pytest.raises(ResourceError) as info:
        await _server().read_resource(uri)
    assert not isinstance(info.value, UnexpectedResourceError)
    assert isinstance(info.value, ResourceNotFoundError) is not_found


async def test_resource_crash_stays_masked():
    with pytest.raises(UnexpectedResourceError) as info:
        await _server().read_resource("forge://broken")
    assert "secret" not in str(info.value)


# Value: protects=_app_error_cause walking past an SDK error level (nested resource/tool call) to the AppError; fails_when=the loop is reduced to a single isinstance(exc.__cause__, AppError) check, re-masking nested-call AppErrors; why_new=existing cases only put the AppError directly under the SDK wrapper; seam=none; no_claim=which wrapper types the SDK itself inserts
async def test_app_error_under_a_nested_sdk_error_is_still_reported():
    with pytest.raises(ToolError) as info:
        await _server().call_tool("wrapped_app_error", {})
    assert not isinstance(info.value, UnexpectedToolError)
    assert str(info.value) == "Error executing tool wrapped_app_error: [not_found] Note not found"


# Value: protects=a real crash raised from an AppError staying masked (as REST returns a 500); fails_when=_app_error_cause walks through non-SDK exceptions and reports the AppError text; why_new=crash test has no AppError in its chain; seam=none; no_claim=SDK crash logging
async def test_crash_raised_from_an_app_error_stays_masked():
    with pytest.raises(UnexpectedToolError) as info:
        await _server().call_tool("crash_from_app_error", {})
    assert str(info.value) == "Error executing tool crash_from_app_error"
    assert "Note not found" not in str(info.value)


# Value: protects=the "[code] " prefix agents branch on (eng review D18), for codes the broker raises; fails_when=_tool_error drops cause.code or the prefix moves; why_new=the cases above use generic codes only; seam=none; no_claim=resource errors (unprefixed by design)
async def test_tool_errors_carry_the_app_error_code_for_agents():
    server = ForgeMCPServer(name="forge-test")

    @server.tool()
    def raises_grant_expired() -> str:
        raise AppError("This grant has expired", status_code=403, code="grant_expired")

    with pytest.raises(ToolError) as info:
        await server.call_tool("raises_grant_expired", {})
    assert str(info.value) == "Error executing tool raises_grant_expired: [grant_expired] This grant has expired"
