"""forge_start_session, forge_list_grantable_secrets, forge_request_secret,
forge_grant_status, forge_http_call (Agent Sessions v1, "MCP surface (v1)").

Every tool here needs a project-bound token (``bound_token_required``
otherwise) and works only in that token's project. forge_start_session needs
forge:read; the four secret tools need forge:secrets. All of them go through
``app.services.agent_sessions.service``, the broker's only public API
(Invariant 7): nothing here reads the vault, and no result carries a secret
value or a secret's encrypted metadata.

The session itself is created by ``ForgeMCPServer.call_tool`` before any
allowed tool runs (a paused token is refused there with agent_paused, eng
review D27); forge_start_session only names it and returns the project
summary. forge_grant_status waits without holding a database session (eng
review D4): it resolves the token in a short session, closes it, then hands
the broker a sessionmaker.
"""

from __future__ import annotations

from mcp.server.mcpserver import Context, MCPServer

from app.database.session import get_sessionmaker
from app.mcp.auth import require_scope
from app.mcp.tools._common import current_scope, require_bound, tool_session
from app.mcp.tools.projects import project_to_mcp_out
from app.services.agent_sessions import service as agent_sessions
from app.services.agent_sessions.service import GrantInfo
from app.services.projects import service as projects_service

_FLOW = (
    "Flow for calling an API with a project secret: forge_list_grantable_secrets -> "
    "forge_request_secret(secret_id, method, host, reason) -> the user approves in Forge -> "
    "forge_grant_status(grant_id, wait_seconds=20) until the status is approved -> make the call "
    "through Forge (forge_http_call), which attaches the key. A grant covers one secret, one HTTP method and one host (any path) for a "
    "limited time. Never ask the user to paste the key."
)


def _grant_out(grant: GrantInfo) -> dict:
    return {
        "grant_id": grant.id,
        "status": grant.status,
        "secret_id": grant.secret_id,
        "method": grant.method,
        "host": grant.host,
        "requested_methods": list(grant.requested_methods),
        "requested_at": grant.requested_at,
        "expires_at": grant.expires_at,
    }


def register(server: MCPServer) -> None:
    @server.tool(
        name="forge_start_session",
        description=(
            "Start (or continue) your Forge agent session and see what this project offers. "
            "Needs a project-bound token; the project is fixed by the token, so there is no "
            "project argument. client_name names you on the user's Agent Sessions page "
            "(e.g. 'Claude Code'). Returns the session id, the project, and counts of grantable "
            "secrets, memories (notes) and prompts. Calling it is optional - any tool call "
            "starts the session - but call it first to tell the user who you are. "
            + _FLOW
        ),
    )
    async def forge_start_session(ctx: Context, client_name: str | None = None) -> dict:
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            project_id = require_bound(scope)
            require_scope(scope, "forge:read")
            info = await agent_sessions.ensure_session(session, scope.token_id, client_name=client_name)
            project, counts = await projects_service.get_project(session, project_id)
            return {
                "session_id": info.id,
                "client_name": info.client_name,
                "started_at": info.started_at,
                "project": project_to_mcp_out(project, counts),
                "counts": await agent_sessions.project_context_counts(session, project_id),
            }

    @server.tool(
        name="forge_list_grantable_secrets",
        description=(
            "List the project's secrets you may ask to use: id, name, allowed hosts and auth "
            "style. Values are never returned - Forge attaches the key to your request itself "
            "once the user approves a grant. Needs forge:secrets. " + _FLOW
        ),
    )
    async def forge_list_grantable_secrets(ctx: Context) -> list[dict]:
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_bound(scope)
            require_scope(scope, "forge:secrets")
            secrets = await agent_sessions.list_grantable_secrets(session, scope.token_id)
            return [
                {
                    "id": s.id,
                    "name": s.name,
                    "allowed_hosts": list(s.allowed_hosts),
                    "auth_style": s.auth_style,
                }
                for s in secrets
            ]

    @server.tool(
        name="forge_request_secret",
        description=(
            "Ask the user to let you use one secret for one HTTP method on one host (any path). "
            "secret_id comes from forge_list_grantable_secrets; host must be one of the secret's "
            "allowed hosts (a bare hostname such as api.github.com); reason is shown to the user. "
            "methods optionally lists other methods (e.g. ['GET']) the user can approve in the "
            "same popup. Returns a grant id and status: 'approved' right away if a live grant "
            "with the same scope exists, otherwise 'pending' - then call forge_grant_status with "
            "wait_seconds to wait for the decision. At most 3 requests can wait at once. "
            "Needs forge:secrets."
        ),
    )
    async def forge_request_secret(
        ctx: Context,
        secret_id: str,
        method: str,
        host: str,
        reason: str,
        methods: list[str] | None = None,
    ) -> dict:
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_bound(scope)
            require_scope(scope, "forge:secrets")
            grant = await agent_sessions.request_grant(
                session,
                scope.token_id,
                secret_id=secret_id,
                method=method,
                host=host,
                reason=reason,
                extra_methods=methods or (),
            )
            return _grant_out(grant)

    @server.tool(
        name="forge_grant_status",
        description=(
            "Check a grant from forge_request_secret: pending, approved (with expires_at), "
            "denied or expired. Pass wait_seconds (up to 20) to wait for the user's decision; it "
            "returns as soon as the grant is decided. While it is still pending, call again. On "
            "denied, do not ask again for the same thing unless the user says so. At most 4 waits "
            "run at once per session ([too_many_waits]). Needs forge:secrets."
        ),
    )
    async def forge_grant_status(ctx: Context, grant_id: str, wait_seconds: float | None = None) -> dict:
        # The token is resolved in a short session that is closed before the
        # wait: no database session is held while waiting (eng review D4).
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_bound(scope)
            require_scope(scope, "forge:secrets")
        grant = await agent_sessions.grant_status(
            get_sessionmaker(), scope.token_id, grant_id, wait_seconds=wait_seconds or 0
        )
        return _grant_out(grant)

    @server.tool(
        name="forge_http_call",
        description=(
            "Call an HTTPS API with a project secret attached by Forge: you never see the key. "
            "Needs an approved grant (forge_request_secret -> forge_grant_status) for exactly this "
            "secret, HTTP method and host; any path on that host. url must be https on the granted "
            "host (port 443, no user@, no IP address). Forge sets Host, Accept-Encoding and the auth "
            "header itself and refuses those, hop-by-hop and X-Forwarded-* headers in `headers`. "
            "Redirects are not followed (a 3xx comes back as-is). Returns status, headers and body "
            "(text, or base64 when binary - see body_encoding); the key is redacted from the response "
            "as [REDACTED:<secret id>], Set-Cookie/Authorization are removed, and bodies over 1 MiB "
            "are cut (truncated: true). Error messages carry a [code]: grant_required, grant_denied, "
            "grant_expired, host_not_allowed, destination_blocked, upstream_timeout (30s), "
            "response_too_large (10 MiB), upstream_error, and response_unreadable: the request WAS "
            "sent and the message gives the upstream status, but Forge couldn't read the reply "
            "(unknown or corrupt encoding, over 10 MiB, or a timeout or broken connection after the "
            "status line) - check whether it took effect before repeating it. Needs forge:secrets."
        ),
    )
    async def forge_http_call(
        ctx: Context,
        secret_id: str,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        # Exactly `str`, not `str | None`: the MCP SDK JSON-parses string
        # arguments for any other annotation, which turned a JSON request
        # body ('{"name": "x"}') into a dict and failed validation (found by
        # the T10 end-to-end test). An empty string sends no body.
        body: str = "",
    ) -> dict:
        # Resolve the token in a short session and close it: the broker opens
        # its own short sessions around the outbound call, so none is held
        # while waiting on the network (eng review D5).
        async with tool_session() as session:
            scope = await current_scope(ctx, session)
            require_bound(scope)
            require_scope(scope, "forge:secrets")
        result = await agent_sessions.http_call(
            get_sessionmaker(),
            scope.token_id,
            secret_id=secret_id,
            method=method,
            url=url,
            headers=headers,
            body=body or None,
        )
        return {
            "status": result.status_code,
            "headers": [[name, value] for name, value in result.headers],
            "body": result.body,
            "body_encoding": result.body_encoding,
            "truncated": result.truncated,
            "redactions": result.redactions,
            "duration_ms": result.duration_ms,
        }
