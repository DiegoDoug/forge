"""POST/GET/DELETE /api/mcp/tokens - provisions, lists, and revokes
persistent MCP bearer tokens (01_SPEC.md SS4.3.1). A REST route, not an MCP
tool - provisioning is an administrative action the human owner takes
(browser session, or the bootstrap token for headless first-run setup),
never something Claude calls on itself.

The bootstrap token is narrow: it can create the first token only (unbound,
never forge:secrets) and can't list or revoke. Everything after that needs
the browser session."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Header

from app.api.deps import SessionDep, require_auth
from app.core.errors import AppError, ForbiddenError, NotFoundError
from app.mcp.auth import require_bootstrap_auth
from app.schemas.mcp_tokens import McpTokenCreatedOut, McpTokenCreateIn, McpTokenOut
from app.services.mcp import tokens as tokens_service
from app.services.mcp.tokens import SETTINGS_PATH

router = APIRouter(prefix="/mcp/tokens", tags=["mcp-tokens"])


async def _require_session_or_bootstrap(
    session: SessionDep,
    forge_session: Annotated[str | None, Cookie()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> str:
    """Accepts EITHER a valid browser session OR a valid, enabled bootstrap
    token, and says which. A fully headless first-run script (bootstrap
    token, no browser session yet) can create the first token before any
    human ever unlocks the UI; each route below decides what the bootstrap
    token may do there (create the first token only; never list or revoke).
    FastAPI has no built-in "OR" dependency combinator; this tries the
    session first and only checks the bootstrap token if that fails.

    The `forge_session` cookie is declared here (not left to require_auth's
    own signature) and passed through explicitly - calling require_auth(...)
    without going through FastAPI's own dependency-injection call would leave
    its Cookie()-marked parameter unresolved (always None), silently making
    every session check fail regardless of whether a valid cookie was sent.
    Caught by an independent Agentic Review during the Milestone 1 gate
    (BLOCKER: cookie-based provisioning was dead code) - see
    reviews/AGENTIC_REVIEW_M1.md and test_mcp_tokens_api.py's
    test_browser_session_alone_can_provision_a_token regression test.

    Catches AppError broadly (not just UnauthorizedError) because
    require_auth also raises SetupRequiredError when first-run setup hasn't
    happened yet - the bootstrap path must still work in that case, since it
    has no dependency on the master password at all (only on
    FORGE_MASTER_KEY, via resolved_mcp_bootstrap_token), which is exactly the
    headless-first-run scenario this route exists for."""
    try:
        await require_auth(session, forge_session)
        return "session"
    except AppError:
        pass
    await require_bootstrap_auth(authorization)
    return "bootstrap"


AuthViaDep = Annotated[str, Depends(_require_session_or_bootstrap)]


@router.post("", response_model=McpTokenCreatedOut, status_code=201)
async def create_token(body: McpTokenCreateIn, session: SessionDep, auth_via: AuthViaDep) -> McpTokenCreatedOut:
    # A project-bound token is what Agent Sessions pauses with "Deny & end
    # session"; that brake is per token. If the bootstrap token (on by
    # default, and possibly in an agent's environment) could mint bound
    # tokens, an agent could replace a paused token on its own. So bound
    # tokens (and with them forge:secrets) need a signed-in browser session.
    if auth_via == "bootstrap" and body.project_id is not None:
        raise ForbiddenError(
            "The bootstrap token can only create unbound tokens; create a project-bound "
            f"token while signed in to Forge ({SETTINGS_PATH})"
        )
    # Once any token exists, setup is done: the bootstrap token (possibly
    # still in an agent's environment) can't mint more unbound tokens.
    token, raw = await tokens_service.issue(
        session,
        name=body.name,
        scopes=body.scopes,
        project_id=body.project_id,
        only_if_first=auth_via == "bootstrap",
    )
    out = McpTokenOut.from_model(token)
    return McpTokenCreatedOut(**out.model_dump(), token=raw)


def _session_only(auth_via: str) -> None:
    if auth_via == "bootstrap":
        raise ForbiddenError(f"The bootstrap token can't list or revoke tokens; sign in to Forge ({SETTINGS_PATH})")


@router.get("", response_model=list[McpTokenOut])
async def list_tokens(session: SessionDep, auth_via: AuthViaDep) -> list[McpTokenOut]:
    _session_only(auth_via)
    tokens = await tokens_service.list_tokens(session)
    return [McpTokenOut.from_model(t) for t in tokens]


@router.delete("/{token_id}", status_code=204)
async def revoke_token(token_id: str, session: SessionDep, auth_via: AuthViaDep) -> None:
    _session_only(auth_via)
    token = await tokens_service.revoke(session, token_id)
    if token is None:
        raise NotFoundError("MCP token not found")
