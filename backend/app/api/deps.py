from __future__ import annotations

from typing import Annotated

from fastapi import Cookie, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, UnauthorizedError
from app.core.security import verify_session_token
from app.database.session import get_session
from app.services.settings import service as settings_service

SessionDep = Annotated[AsyncSession, Depends(get_session)]


class SetupRequiredError(AppError):
    def __init__(self) -> None:
        super().__init__("Complete first-run setup before continuing", status_code=401, code="setup_required")


async def require_auth(
    session: SessionDep,
    forge_session: Annotated[str | None, Cookie()] = None,
) -> None:
    config = await settings_service.get_config(session)
    if config.master_password_hash is None:
        raise SetupRequiredError()
    if not forge_session or not verify_session_token(forge_session, config.master_password_hash):
        raise UnauthorizedError("Session expired or invalid, please unlock Forge again")


AuthDep = Depends(require_auth)


_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# What a browser sends for the app's own requests ("none": the user typed or
# bookmarked the URL).
_OWN_SITE = frozenset({"same-origin", "none"})


class CrossSiteRequestError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "This request came from another site", status_code=403, code="cross_site_request"
        )


# The header the app's own API client sends on every request
# (frontend/lib/api-client.ts). A cross-site form post can't set a custom
# header, and a cross-site fetch that sets one needs a CORS preflight Forge
# doesn't answer.
FORGE_REQUEST_HEADER = "x-forge-request"


async def require_same_origin(request: Request) -> None:
    """CSRF guard for state-changing routes that take no JSON body (Agent
    Sessions' deny, deny & end, revoke, end and resume). JSON routes are
    covered by their content type (docs/Security.md); a body-less POST is a
    plain form post a browser sends without a preflight, and SameSite=Lax
    still sends the cookie from another port on the same host.

    Two checks: a browser's Sec-Fetch-Site must not be cross-site, and the
    request must carry ``X-Forge-Request`` or a JSON content type. The second
    one matters on Forge's default plain-HTTP LAN deployment, where browsers
    send no Sec-Fetch-Site at all (Fetch Metadata is sent only to HTTPS and
    localhost origins). Scripts that hold the cookie add the header."""
    if request.method not in _UNSAFE_METHODS:
        return
    site = request.headers.get("sec-fetch-site")
    if site is not None and site.lower() not in _OWN_SITE:
        raise CrossSiteRequestError()
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if FORGE_REQUEST_HEADER not in request.headers and content_type != "application/json":
        raise CrossSiteRequestError()


SameOriginDep = Depends(require_same_origin)


def session_cookie_kwargs() -> dict:
    settings = get_settings()
    return {
        "key": settings.session_cookie_name,
        "httponly": True,
        "samesite": "lax",
        "secure": settings.session_cookie_secure,
        "max_age": settings.session_ttl_minutes * 60,
        "path": "/",
    }
