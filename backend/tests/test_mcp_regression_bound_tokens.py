"""D10 regression contract for the surfaces Agent Sessions v1 changed.

The four approved tests and where each lives:

1. Unbound tokens behave as before: here (the auth middleware passes the
   request through untouched) plus test_mcp_bound_tokens.py (tools list,
   static projects resource, every project reachable, no agent events).
2. Migration keeps existing tokens' scopes and leaves them unbound:
   test_agent_sessions_migration.py::test_existing_tokens_keep_scopes_and_stay_unbound_and_secrets_stay_off.
3. The static guard still fails on planted direct and transitive vault
   imports: test_mcp_tools_static_checks.py (test_guard_catches_*).
4. Search results unchanged after the search-import move: dropped with the
   move itself (eng review D13).

The existing MCP suites run with their assertions unchanged, apart from the
three D18 `[code]`-prefix updates the user approved.
"""

from __future__ import annotations

import contextlib

import pytest

from app.mcp import auth as mcp_auth
from app.services.mcp.tokens import McpTokenContext

BODY = (
    b'{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"forge_search",'
    b'"arguments":{"query":"caf\xc3\xa9 \\u00e9 \\"quoted\\"","limit":3}}}'
)


@pytest.fixture
def middleware(monkeypatch):
    """The real middleware around a recording inner app; token checks are
    stubbed so only the middleware's own behavior is under test."""
    seen: dict = {}

    async def inner(scope, receive, send):
        chunks = []
        while True:
            message = await receive()
            chunks.append(message)
            if not message.get("more_body"):
                break
        seen["messages"] = chunks
        seen["context"] = scope["state"]["mcp_token_context"]
        seen["headers"] = list(scope["headers"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    def make(context: McpTokenContext):
        @contextlib.asynccontextmanager
        async def session():
            yield object()

        async def verify(_session, token):
            return context if token == "tok" else None

        async def touch(_session, _token_id):
            return None

        monkeypatch.setattr(mcp_auth, "get_sessionmaker", lambda: session)
        monkeypatch.setattr(mcp_auth.tokens_service, "verify", verify)
        monkeypatch.setattr(mcp_auth.tokens_service, "touch_last_used", touch)
        return mcp_auth.McpBearerAuthMiddleware(inner)

    return make, seen


async def _send_through(app, chunks: list[bytes]):
    headers = [(b"authorization", b"Bearer tok"), (b"content-type", b"application/json"), (b"x-extra", b"kept")]
    scope = {"type": "http", "method": "POST", "path": "/mcp/", "headers": headers, "query_string": b""}
    queue = [
        {"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1} for i, chunk in enumerate(chunks)
    ]
    sent = []

    async def receive():
        return queue.pop(0)

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    return sent, headers


@pytest.mark.parametrize("chunked", [False, True])
async def test_unbound_token_requests_reach_mcp_byte_identical(middleware, chunked):
    make, seen = middleware
    app = make(McpTokenContext(token_id="t1", name="old", scopes=frozenset({"forge:read"})))
    chunks = [BODY[:40], BODY[40:]] if chunked else [BODY]
    sent, headers = await _send_through(app, chunks)

    assert [m["body"] for m in seen["messages"]] == chunks, "every body chunk forwarded as sent"
    assert b"".join(m["body"] for m in seen["messages"]) == BODY
    assert seen["headers"] == headers, "headers forwarded unchanged"
    assert seen["context"].project_id is None, "an old token stays unbound"
    assert sent[0]["status"] == 200


async def test_bound_tokens_go_through_the_same_unchanged_path(middleware):
    """Binding is enforced in the server's call_tool (D14), not by rewriting
    or reading requests in the middleware."""
    make, seen = middleware
    app = make(McpTokenContext(token_id="t2", name="agent", scopes=frozenset({"forge:read"}), project_id="p1"))
    await _send_through(app, [BODY])
    assert b"".join(m["body"] for m in seen["messages"]) == BODY
    assert seen["context"].project_id == "p1"


async def test_requests_without_a_valid_token_never_reach_mcp(middleware):
    make, seen = middleware
    app = make(McpTokenContext(token_id="t1", name="old", scopes=frozenset()))
    scope = {"type": "http", "method": "POST", "path": "/mcp/", "headers": [(b"authorization", b"Bearer nope")]}
    sent = []

    async def receive():
        return {"type": "http.request", "body": BODY, "more_body": False}

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    assert sent[0]["status"] == 401 and "messages" not in seen
