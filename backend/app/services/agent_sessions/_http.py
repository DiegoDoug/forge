"""Outbound HTTPS transport for ``forge_http_call`` (private to the package).

Phase 2 of the call-through (eng review D5): no database session is open
while this runs. One call sends one request, carrying one secret's auth
header, to one allow-listed host, and returns the raw response:

    parse_url (D8) → request headers (D15, D14) → resolve once → every
    address public (D19) → TLS to a checked IP, SNI and certificate checked
    against the hostname → stream the raw body, ≤ 10 MiB (D11) → RawResponse

Grants, decryption, scrubbing, decompression, the 1 MiB return cap and the
timeline are not done here: ``service.py`` and ``_scrub.py`` own them.

Invariant 1: this module never logs, its library loggers are silenced for the
duration of a call, and every error it raises is one of the ``AppError``
classes below, raised ``from None`` with no ``__context__``, whose message
never carries library exception text, header values or the query string.
Nothing outside the package may import this module (Invariant 7).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import socket
import ssl
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from ipaddress import IPv4Address, IPv6Address, IPv6Network, ip_address

import anyio
import certifi
import httpcore
import httpx
from fastapi import status

from app.core.errors import AppError

from ._hosts import HostNotAllowedError, InvalidRequestError, normalize_host

HTTPS_PORT = 443
CONNECT_TIMEOUT_SECONDS = 10.0  # eng review D6
TOTAL_TIMEOUT_SECONDS = 30.0  # eng review D6: DNS, connect, request and body
MAX_RAW_BODY_BYTES = 10 * 1024 * 1024  # eng review D11 (raw; T6 caps decoded)
ACCEPT_ENCODING = "gzip, deflate, br"  # eng review D15: what _scrub can decode

# RFC 9110 token (header names, methods) and field-value. The value grammar is
# h11's minus obs-text: visible ASCII, inner spaces/tabs only, so nothing we
# send can make h11 (or the server) choke on it (eng review D14).
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_FIELD_VALUE = re.compile(r"(?:[\x21-\x7e]+(?:[ \t]+[\x21-\x7e]+)*)?")

# Headers Forge sets itself or that steer the connection rather than the API
# (eng review D15). Agents can't send them and a secret can't be attached
# under them.
_FORGE_CONTROLLED_HEADERS = frozenset(
    {
        "host",
        "accept-encoding",
        "connection",
        "keep-alive",
        "te",
        "trailer",
        "upgrade",
        "transfer-encoding",
        "content-length",
        "forwarded",
        # Method overrides: a grant is for one method, and many APIs treat a
        # POST carrying one of these as DELETE, PUT or PATCH.
        "x-http-method-override",
        "x-http-method",
        "x-method-override",
    }
)
_FORGE_CONTROLLED_PREFIXES = ("proxy-", "x-forwarded-")

_NAT64 = IPv6Network("64:ff9b::/96")
# Deprecated IPv4-compatible addresses: judged by the IPv4 address they carry.
_IPV4_COMPATIBLE = IPv6Network("::/96")
# Deprecated site-local addresses, which Python's tables call global.
_SITE_LOCAL = IPv6Network("fec0::/10")

Resolver = Callable[[str], Awaitable[Sequence[str]]]


# ---------------------------------------------------------------- errors ----
# Codes reach the agent as "[code]" (eng review D18). Status codes, for the
# REST envelope: 403 for what Forge refuses to send, 504 for a timeout, 502
# for anything the upstream did wrong (including an oversized response: the
# agent's request wasn't too large, the reply was, so not 413).


class DestinationBlockedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "This host resolves to a private or reserved network address",
            status_code=status.HTTP_403_FORBIDDEN,
            code="destination_blocked",
        )


class UpstreamTimeoutError(AppError):
    def __init__(self) -> None:
        super().__init__(
            f"The host did not answer within {CONNECT_TIMEOUT_SECONDS:.0f}s to connect "
            f"or {TOTAL_TIMEOUT_SECONDS:.0f}s in total",
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            code="upstream_timeout",
        )


class ResponseTooLargeError(AppError):
    def __init__(self) -> None:
        super().__init__(
            f"The response is larger than {MAX_RAW_BODY_BYTES // (1024 * 1024)} MiB",
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="response_too_large",
        )


class UpstreamError(AppError):
    """Any transport failure: DNS, connect, TLS, protocol. Deliberately
    generic; the library's own message may quote header values (D14)."""

    def __init__(self, message: str = "The request failed (connection, TLS or protocol error)") -> None:
        super().__init__(
            message, status_code=status.HTTP_502_BAD_GATEWAY, code="upstream_error"
        )


class SecretNotSendableError(AppError):
    """The secret's value or agent-access settings can't form a valid auth
    header. Same code as ``service.NotGrantableError``: it's the user's
    setting to fix, not the agent's request."""

    def __init__(self) -> None:
        super().__init__(
            "This secret can't be sent in an HTTP header with its current value or "
            "agent access settings; ask the user to fix them",
            status_code=status.HTTP_403_FORBIDDEN,
            code="not_grantable",
        )


# ------------------------------------------------------------ public data ----


@dataclass(frozen=True)
class AuthConfig:
    """How the secret is attached (the secret's ``agent_auth_*`` columns).
    Holds no secret value, so it is safe to log or compare."""

    style: str  # "bearer" | "header" | "basic"
    header_name: str | None = None  # style "header"
    basic_role: str | None = None  # style "basic": "username" | "password"
    basic_username: str | None = None  # style "basic", role "password"


@dataclass(frozen=True)
class Target:
    host: str  # normalized, equal to the granted host
    target: str  # path + query, as sent on the request line
    path: str  # path without the query string: the only form callers record


@dataclass(frozen=True)
class RawResponse:
    """The upstream reply, unscrubbed and undecoded: input for ``_scrub``.
    Header values are decoded as latin-1 (lossless). Carries no request
    header, so no secret value Forge put there."""

    status_code: int
    headers: tuple[tuple[str, str], ...]
    body: bytes
    duration_ms: int
    path: str


# ------------------------------------------------------------- URL (D8) -----


def parse_url(url: str, expected_host: str) -> Target:
    """The one URL parser for call-through (eng review D8). Rejects userinfo,
    any scheme but https, IP-literal hosts and any port but 443, normalizes the
    host like allowed hosts are, and requires it to equal ``expected_host``
    (the granted host, already normalized). The returned target is rebuilt on
    that host, so the request can only go where the grant says."""
    if not isinstance(url, str) or not url or any(
        c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F or c == "\\" for c in url
    ):
        raise InvalidRequestError(
            "The URL is empty or contains whitespace, control characters or a backslash"
        )
    try:
        parsed: httpx.URL | None = httpx.URL(url)
    except Exception:  # InvalidURL's message quotes the URL, query included
        parsed = None
    if parsed is None:
        raise InvalidRequestError("The URL could not be parsed")
    if parsed.scheme != "https":
        raise InvalidRequestError("Only https:// URLs are allowed")
    if parsed.userinfo:
        raise InvalidRequestError("URLs may not contain a username or password")
    if parsed.port not in (None, HTTPS_PORT):  # httpx reports :443 as None
        raise InvalidRequestError("Only the default HTTPS port (443) is allowed")
    host = normalize_host(parsed.host)
    if host != expected_host:
        raise HostNotAllowedError()
    target = parsed.raw_path.decode("ascii")
    return Target(host=host, target=target, path=target.partition("?")[0] or "/")


# ------------------------------------------------------- headers (D14/D15) ---


# A key is never sent as a cookie: a cookie jar along the way would keep and
# replay it. Agents may still send their own Cookie header.
_NOT_FOR_SECRETS = frozenset({"cookie"})


def is_reserved_secret_header(name: str) -> bool:
    """Header names a secret can't be attached under: the single rule for the
    agent-access form and the transport."""
    return _is_forge_controlled(name) or name.lower() in _NOT_FOR_SECRETS


def _is_forge_controlled(name: str) -> bool:
    lowered = name.lower()
    return lowered in _FORGE_CONTROLLED_HEADERS or lowered.startswith(
        _FORGE_CONTROLLED_PREFIXES
    )


def _has_control_chars(value: str) -> bool:
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in value)


def auth_header(auth: AuthConfig, secret_value: str) -> tuple[str, str]:
    """The (name, value) Forge attaches, per the secret's auth style. The
    built value is checked against the header-value grammar before every
    call (eng review D14): a pasted key with a newline, a trailing space or
    a non-ASCII character is refused here, before anything is sent, instead
    of reaching an HTTP library whose error would quote it."""
    if not isinstance(secret_value, str) or _has_control_chars(secret_value):
        raise SecretNotSendableError()
    if auth.style == "bearer":
        name, value = "Authorization", f"Bearer {secret_value}"
    elif auth.style == "header":
        name = auth.header_name or ""
        if not _TOKEN.fullmatch(name) or is_reserved_secret_header(name):
            raise SecretNotSendableError()
        value = secret_value
    elif auth.style == "basic":
        if auth.basic_role == "username":
            user, password = secret_value, ""
        elif auth.basic_role == "password":
            user, password = auth.basic_username or "", secret_value
        else:
            raise SecretNotSendableError()
        if not user or ":" in user or _has_control_chars(user):
            raise SecretNotSendableError()
        token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        name, value = "Authorization", f"Basic {token}"
    else:
        raise SecretNotSendableError()
    if not _FIELD_VALUE.fullmatch(value):
        raise SecretNotSendableError()
    return name, value


def _check_agent_header(name: object, value: object, auth_name: str) -> None:
    """Agent headers: valid grammar, nothing Forge controls (D15), nothing
    that collides with the auth header. Messages never echo a value."""
    if not isinstance(name, str) or not _TOKEN.fullmatch(name):
        raise InvalidRequestError("A header name is not a valid HTTP header name")
    if _is_forge_controlled(name):
        raise InvalidRequestError(f"Forge sets or refuses the {name} header itself")
    if name.lower() == auth_name.lower():
        raise InvalidRequestError(
            f"Forge attaches the secret as {name}; don't send that header"
        )
    if not isinstance(value, str) or not _FIELD_VALUE.fullmatch(value):
        raise InvalidRequestError(
            f"The value of {name} is not a valid HTTP header value "
            "(visible ASCII, no leading or trailing spaces, no control characters)"
        )


def request_headers(
    host: str,
    agent_headers: Mapping[str, str] | None,
    auth: AuthConfig,
    secret_value: str,
) -> list[tuple[str, str]]:
    """Host and Accept-Encoding set by Forge (D15), the agent's headers, then
    the auth header."""
    auth_name, auth_value = auth_header(auth, secret_value)
    headers = [("Host", host)]
    for name, value in (agent_headers or {}).items():
        _check_agent_header(name, value, auth_name)
        headers.append((name, value))
    headers.append(("Accept-Encoding", ACCEPT_ENCODING))
    headers.append((auth_name, auth_value))
    return headers


# ------------------------------------------------------ destinations (D19) ---


def is_public_address(address: str) -> bool:
    """``is_global``, after unwrapping IPv4-mapped, IPv4-compatible (::/96) and
    NAT64 (64:ff9b::/96) IPv6 to the IPv4 address they carry (eng review D19).
    Multicast and site-local fec0::/10 are refused too: Python counts some of
    those as global."""
    try:
        ip: IPv4Address | IPv6Address = ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64 or ip in _IPV4_COMPATIBLE:
            ip = IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip in _SITE_LOCAL:
            return False
    return ip.is_global and not ip.is_multicast


async def system_resolver(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, HTTPS_PORT, type=socket.SOCK_STREAM
    )
    return [info[4][0] for info in infos]


async def _checked_addresses(host: str, resolver: Resolver) -> list[str]:
    """Resolve once; refuse the call if any address is not public. The
    returned addresses are the only ones the connection may use."""
    try:
        resolved: Sequence[str] | None = await resolver(host)
    except Exception:  # gaierror text is not ours to pass on
        resolved = None
    addresses = list(dict.fromkeys(resolved or ()))
    if not addresses:
        raise UpstreamError("Could not resolve the host")
    if not all(is_public_address(a) for a in addresses):
        raise DestinationBlockedError()
    return addresses


# ---------------------------------------------------- pinned transport -----


class _PinnedBackend(httpcore.AsyncNetworkBackend):
    """Dials only the addresses that passed the D19 check, and only for the
    allowed host on 443. It never resolves a name, so no second DNS lookup can
    rebind the connection. httpcore still starts TLS with
    ``server_hostname=<host>``: SNI and certificate checks use the hostname."""

    def __init__(
        self, host: str, addresses: Sequence[str], inner: httpcore.AsyncNetworkBackend
    ) -> None:
        self._host = host
        self._addresses = tuple(addresses)
        self._inner = inner

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: object = None,
    ) -> httpcore.AsyncNetworkStream:
        if host != self._host or port != HTTPS_PORT:
            raise httpcore.ConnectError("unexpected origin")
        for address in self._addresses:
            try:
                return await self._inner.connect_tcp(
                    address,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, OSError):
                continue  # next checked address; timeouts propagate
        raise httpcore.ConnectError("no checked address accepted the connection")

    async def connect_unix_socket(self, *args: object, **kwargs: object) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("unix sockets are not used")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _PinnedTransport(httpx.AsyncHTTPTransport):
    """httpx's transport over a pool that uses ``_PinnedBackend``. httpx has
    no network-backend option, so the pool it builds is replaced; its request
    mapping and exception handling are reused. A test fails if the
    replacement stops taking effect (the connection would no longer go to
    the checked IP)."""

    def __init__(
        self, *, ssl_context: ssl.SSLContext, network_backend: httpcore.AsyncNetworkBackend
    ) -> None:
        super().__init__(verify=ssl_context, http2=False, retries=0, trust_env=False)
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl_context,
            max_connections=1,
            http1=True,
            http2=False,
            retries=0,
            network_backend=network_backend,
        )


@lru_cache(maxsize=1)
def _default_ssl_context() -> ssl.SSLContext:
    """httpx's default trust store (certifi), hostname checking on."""
    return ssl.create_default_context(cafile=certifi.where())


# ------------------------------------------------------- logging (Inv. 1) ---
# httpx logs every request URL (query included) at INFO; httpcore's DEBUG
# trace logs response headers. Records from these loggers are dropped while a
# broker call runs in the current task; other httpx users are unaffected.

_IN_BROKER_CALL: ContextVar[bool] = ContextVar("agent_sessions_http_call", default=False)
_LIBRARY_LOGGERS = (
    "httpx",
    "httpcore",
    "httpcore.connection",
    "httpcore.connection_pool",
    "httpcore.http11",
    "httpcore.http2",
    "httpcore.proxy",
    "httpcore.socks",
)


class _DropDuringBrokerCall(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _IN_BROKER_CALL.get()


_LOG_FILTER = _DropDuringBrokerCall()
for _name in _LIBRARY_LOGGERS:
    logging.getLogger(_name).addFilter(_LOG_FILTER)


# ------------------------------------------------------------------ call ----


async def _read_capped(response: httpx.Response) -> bytes:
    """The raw (still encoded) body, failing past 10 MiB (D11) without
    reading further."""
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_RAW_BODY_BYTES:
        raise ResponseTooLargeError()
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_raw():
        size += len(chunk)
        if size > MAX_RAW_BODY_BYTES:
            raise ResponseTooLargeError()
        chunks.append(chunk)
    return b"".join(chunks)


async def _exchange(
    *,
    method: str,
    target: Target,
    addresses: Sequence[str],
    headers: list[tuple[str, str]],
    content: bytes | None,
    network_backend: httpcore.AsyncNetworkBackend,
    ssl_context: ssl.SSLContext,
    connect_timeout: float,
    total_timeout: float,
    received_status: list[int],
) -> tuple[int, tuple[tuple[str, str], ...], bytes]:
    transport = _PinnedTransport(
        ssl_context=ssl_context,
        network_backend=_PinnedBackend(target.host, addresses, network_backend),
    )
    async with httpx.AsyncClient(
        transport=transport,
        trust_env=False,  # no proxy, netrc or env CA can bypass pinning (D19)
        follow_redirects=False,  # a 3xx goes back to the agent as-is
        timeout=httpx.Timeout(total_timeout, connect=connect_timeout),
    ) as client:
        request = client.build_request(
            method,
            httpx.URL(scheme="https", host=target.host, raw_path=target.target.encode("ascii")),
            headers=headers,
            content=content,
        )
        response = await client.send(request, stream=True)
        # The status line is in: the request reached the host and ran.
        received_status.append(response.status_code)
        try:
            body = await _read_capped(response)
        finally:
            await response.aclose()
    raw_headers = tuple(
        (name.decode("latin-1"), value.decode("latin-1"))
        for name, value in response.headers.raw
    )
    return response.status_code, raw_headers, body


async def send(
    *,
    method: str,
    url: str,
    expected_host: str,
    auth: AuthConfig,
    secret_value: str,
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    resolver: Resolver = system_resolver,
    network_backend: httpcore.AsyncNetworkBackend | None = None,
    ssl_context: ssl.SSLContext | None = None,
    connect_timeout: float = CONNECT_TIMEOUT_SECONDS,
    total_timeout: float = TOTAL_TIMEOUT_SECONDS,
) -> RawResponse:
    """Send one request with the secret attached and return the raw reply.

    ``expected_host`` is the granted host (already normalized); the URL's host
    must equal it. Everything is validated before the network is touched.
    ``resolver``, ``network_backend``, ``ssl_context`` and the timeouts are
    test seams; production code passes none of them.

    Raises only ``InvalidRequestError`` (URL, method, body or agent headers),
    ``HostNotAllowedError``, ``SecretNotSendableError``,
    ``DestinationBlockedError``, ``UpstreamTimeoutError``,
    ``ResponseTooLargeError`` or ``UpstreamError``. A failure once the
    network part started carries ``upstream_status``: the status the host
    answered with if it came after the status line (so the request ran),
    else None. Errors raised before that (URL, headers) don't have it.
    """
    if not isinstance(method, str) or not _TOKEN.fullmatch(method):
        raise InvalidRequestError("The method is not a valid HTTP method")
    if content is not None and not isinstance(content, bytes):
        raise InvalidRequestError("The body must be bytes")
    target = parse_url(url, expected_host)
    built_headers = request_headers(target.host, headers, auth, secret_value)

    failure: AppError | None = None
    received_status: list[int] = []
    in_call = _IN_BROKER_CALL.set(True)
    started = time.monotonic()
    try:
        with anyio.fail_after(total_timeout):
            addresses = await _checked_addresses(target.host, resolver)
            status_code, raw_headers, body = await _exchange(
                method=method,
                target=target,
                addresses=addresses,
                headers=built_headers,
                content=content,
                network_backend=network_backend or httpcore.AnyIOBackend(),
                ssl_context=ssl_context or _default_ssl_context(),
                connect_timeout=connect_timeout,
                total_timeout=total_timeout,
                received_status=received_status,
            )
    except AppError as exc:  # ours: messages are already safe
        failure = exc
    except (TimeoutError, httpx.TimeoutException):
        failure = UpstreamTimeoutError()
    except Exception:  # D14: never pass library text on
        failure = UpstreamError()
    finally:
        _IN_BROKER_CALL.reset(in_call)
    if failure is not None:
        # Set when the host had already answered with a status line (a body
        # over 10 MiB, a timeout or a broken connection while reading it):
        # the request ran, and the broker tells the agent so.
        failure.upstream_status = received_status[0] if received_status else None
        # Raised outside the except block and stripped, so neither
        # __context__, __cause__ nor the traceback leads back to a library
        # exception whose text may quote a header value.
        failure.__context__ = None
        raise failure.with_traceback(None) from None

    return RawResponse(
        status_code=status_code,
        headers=raw_headers,
        body=body,
        duration_ms=int((time.monotonic() - started) * 1000),
        path=target.path,
    )
