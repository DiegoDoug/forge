"""Host normalization shared by grants and the outbound transport (private).

``service`` (allowed hosts, grant requests) and ``_http`` (the agent's URL)
must read a hostname the same way, so both use ``normalize_host`` from here.
It lives in its own module so ``_http`` never imports ``service`` (which will
import ``_http``). ``service`` re-exports both names below; callers outside the
package keep using ``service.normalize_host`` and ``service.InvalidRequestError``.
"""

from __future__ import annotations

import re
from ipaddress import ip_address

from fastapi import status

from app.core.errors import AppError

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?")


class InvalidRequestError(AppError):
    def __init__(self, message: str) -> None:
        super().__init__(
            message, status_code=status.HTTP_400_BAD_REQUEST, code="invalid_request"
        )


class HostNotAllowedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "This host is not on the secret's allowed hosts",
            status_code=status.HTTP_403_FORBIDDEN,
            code="host_not_allowed",
        )


def normalize_host(raw: str) -> str:
    """One normalization for allowed hosts and request hosts (eng review D8):
    lowercase, one trailing dot stripped, IDNA-encoded. Rejects anything that
    is not a bare DNS name: ports, userinfo, paths, IP literals."""
    host = (raw or "").strip()
    if (
        not host
        or any(c in host for c in "/:@?#[]\\ \t")
        or any(ord(c) < 0x21 for c in host)
    ):
        raise InvalidRequestError("Host must be a bare hostname such as api.github.com")
    host = host.removesuffix(".")
    try:
        ip_address(host)
    except ValueError:
        pass
    else:
        raise InvalidRequestError(
            "IP addresses are not allowed; use the API's hostname"
        )
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise InvalidRequestError("Host is not a valid hostname") from None
    labels = host.split(".")
    if (
        len(labels) < 2
        or any(not label or len(label) > 63 for label in labels)
        or len(host) > 253
    ):
        raise InvalidRequestError("Host is not a valid hostname")
    if not all(_LABEL.fullmatch(label) for label in labels):
        raise InvalidRequestError("Host is not a valid hostname")
    return host
