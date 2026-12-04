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
        try:
            raise NotFoundError("Note not found")
        except NotFoundError as exc:
            raise RuntimeError("lookup failed") from exc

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
        ("raises_app_error", "query must be 1-200 characters"),
        ("raises_forbidden", "MCP token lacks required scope: forge:write"),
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


async def test_resource_crash_stays_masked():
    with pytest.raises(UnexpectedResourceError) as info:
        await _server().read_resource("forge://broken")
    assert "secret" not in str(info.value)


# Value: protects=_app_error_cause walking past the first __cause__ link to an AppError deeper in the chain; fails_when=the loop is reduced to a single isinstance(exc.__cause__, AppError) check, re-masking AppErrors wrapped by intermediate exceptions; why_new=existing cases only put the AppError directly under the SDK wrapper; seam=none; no_claim=which wrapper types the SDK itself inserts
async def test_app_error_deeper_in_the_cause_chain_is_still_reported():
    with pytest.raises(ToolError) as info:
        await _server().call_tool("wrapped_app_error", {})
    assert not isinstance(info.value, UnexpectedToolError)
    assert str(info.value) == "Error executing tool wrapped_app_error: Note not found"
    assert "lookup failed" not in str(info.value)
