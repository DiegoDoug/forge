"""Best-effort scrubbing of an upstream response before the agent sees it
(Invariant 1, eng review D11 and D15). Private to the package.

Order matters and is fixed here:

1. Drop credential-bearing and hop-by-hop response headers, and any header
   named like the secret's auth header.
2. Decode the body (gzip / deflate / br), refusing an unknown or stacked
   ``Content-Encoding`` (D15) and anything over 10 MiB once decoded (D11, so
   a small compressed body can't expand without bound).
3. Replace every form of the key Forge knows about, in header values and in
   the whole decoded body, with ``[REDACTED:<secret id>]``.
4. Only then cut the body to 1 MiB (marked truncated), and set
   ``Content-Length`` to what is actually returned; ``Content-Encoding`` is
   gone because the body is now plain.

This is *best effort*, not a guarantee: an allowed host that reflects the
key split, partly, or in an encoding not listed here defeats it. That residual
risk is accepted and recorded in the threat model (T14+); it is why each
secret has its own short host allow-list.
"""

from __future__ import annotations

import base64
import json
import re
import zlib
from dataclasses import dataclass
from urllib.parse import quote, quote_plus

import brotli
from fastapi import status

from app.core.errors import AppError

from ._http import (
    MAX_RAW_BODY_BYTES,
    AuthConfig,
    RawResponse,
    ResponseTooLargeError,
    UpstreamError,
    auth_header,
)

MAX_DECODED_BODY_BYTES = MAX_RAW_BODY_BYTES  # 10 MiB, after decoding (D11)
MAX_RETURNED_BODY_BYTES = 1024 * 1024  # 1 MiB to the agent (D11)

# Never returned to the agent, whatever their value.
_CREDENTIAL_HEADERS = frozenset(
    {
        "set-cookie",
        "set-cookie2",
        "authorization",
        "proxy-authorization",
        "proxy-authenticate",
    }
)
# Hop-by-hop (RFC 9110 §7.6.1) plus the two Forge recomputes.
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "proxy-connection",
    }
)
_RECOMPUTED_HEADERS = frozenset({"content-encoding", "content-length"})


class UnsupportedEncodingError(AppError):
    """The upstream used a Content-Encoding Forge can't decode, or stacked
    several (D15). Scrubbing needs the plain body, so the call fails."""

    def __init__(self) -> None:
        super().__init__(
            "The response uses a content encoding Forge can't decode",
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="unsupported_encoding",
        )


@dataclass(frozen=True)
class ScrubbedResponse:
    """What the agent receives. ``redactions`` counts replaced occurrences
    (headers and body); it never says where or what they were."""

    status_code: int
    headers: tuple[tuple[str, str], ...]
    body: bytes
    truncated: bool
    redactions: int


def scrub(
    raw: RawResponse, *, secret_id: str, secret_value: str, auth: AuthConfig
) -> ScrubbedResponse:
    pattern = _redaction_pattern(secret_value, auth)
    marker = f"[REDACTED:{secret_id}]".encode("ascii")

    body = _decode_body(raw.headers, raw.body)
    redactions = 0

    headers: list[tuple[str, str]] = []
    auth_name = auth_header(auth, secret_value)[0].lower()
    for name, value in raw.headers:
        lowered = name.lower()
        if (
            lowered in _CREDENTIAL_HEADERS
            or lowered in _HOP_BY_HOP_HEADERS
            or lowered in _RECOMPUTED_HEADERS
        ):
            continue
        if lowered == auth_name:
            continue
        if pattern.search(name.encode("latin-1", "replace")):
            redactions += 1  # a header *named* with the key is dropped whole
            continue
        scrubbed, count = pattern.subn(marker, value.encode("latin-1", "replace"))
        redactions += count
        headers.append((name, scrubbed.decode("latin-1")))

    body, count = pattern.subn(marker, body)
    redactions += count

    truncated = len(body) > MAX_RETURNED_BODY_BYTES
    if truncated:
        body = body[:MAX_RETURNED_BODY_BYTES]
    headers.append(("Content-Length", str(len(body))))
    return ScrubbedResponse(
        status_code=raw.status_code,
        headers=tuple(headers),
        body=body,
        truncated=truncated,
        redactions=redactions,
    )


# ------------------------------------------------------------- redaction ----


def _b64_forms(data: bytes) -> set[bytes]:
    forms = set()
    for encoded in (base64.b64encode(data), base64.urlsafe_b64encode(data)):
        forms.add(encoded)
        forms.add(encoded.rstrip(b"="))
    return forms


def _percent_forms(value: str) -> set[bytes]:
    forms = set()
    for encoded in (
        quote(value, safe=""),
        quote_plus(value, safe=""),
        # JavaScript's encodeURIComponent leaves !*'() unescaped.
        quote(value, safe="-_.!~*'()"),
    ):
        forms.add(encoded.encode("ascii"))
        # Percent escapes are case-insensitive (%2F == %2f).
        forms.add(
            re.sub(r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), encoded).encode(
                "ascii"
            )
        )
    return forms


def _json_forms(value: str) -> set[bytes]:
    """The key inside a JSON string: escaped quotes, backslashes and control
    characters, non-ASCII as is or as \\u escapes, and / as \\/ (PHP and
    others)."""
    forms = set()
    for ensure_ascii in (True, False):
        escaped = json.dumps(value, ensure_ascii=ensure_ascii)[1:-1]
        forms.add(escaped.encode("utf-8"))
        forms.add(escaped.replace("/", "\\/").encode("utf-8"))
    return forms


def redaction_forms(secret_value: str, auth: AuthConfig) -> set[bytes]:
    """Every form of the key Forge replaces: raw; base64 (standard and
    URL-safe, padded and unpadded); URL-encoded (Python and JavaScript
    styles); JSON-string escaped (with and without \\/); hex (both cases);
    and, for basic auth, the base64 of the exact ``user:pass`` Forge sent."""
    raw = secret_value.encode("utf-8")
    forms = {raw, raw.hex().encode("ascii"), raw.hex().upper().encode("ascii")}
    forms |= _b64_forms(raw)
    forms |= _percent_forms(secret_value)
    forms |= _json_forms(secret_value)
    _, value = auth_header(auth, secret_value)
    if value.startswith("Basic "):
        token = value.removeprefix("Basic ").encode("ascii")
        forms |= {token, token.rstrip(b"=")}
        forms |= _b64_forms(base64.b64decode(token))
    return {f for f in forms if f}


def _redaction_pattern(secret_value: str, auth: AuthConfig) -> re.Pattern[bytes]:
    # Longest first, so a longer form is replaced whole rather than around a
    # shorter one it contains.
    forms = sorted(redaction_forms(secret_value, auth), key=len, reverse=True)
    return re.compile(b"|".join(re.escape(f) for f in forms))


# -------------------------------------------------------------- decoding ----


def _content_encodings(headers: tuple[tuple[str, str], ...]) -> list[str]:
    codings: list[str] = []
    for name, value in headers:
        if name.lower() == "content-encoding":
            codings += [c.strip().lower() for c in value.split(",") if c.strip()]
    return [c for c in codings if c != "identity"]


def _decode_body(headers: tuple[tuple[str, str], ...], body: bytes) -> bytes:
    codings = _content_encodings(headers)
    # HEAD, 204 and 304 responses keep Content-Encoding with no body, and an
    # empty stream is not a valid compressed one.
    if not body:
        return body
    if not codings:
        if len(body) > MAX_DECODED_BODY_BYTES:
            raise ResponseTooLargeError()
        return body
    if len(codings) > 1:
        raise UnsupportedEncodingError()
    coding = codings[0]
    try:
        if coding in ("gzip", "x-gzip"):
            return _inflate(body, zlib.MAX_WBITS | 16, members=True)
        if coding == "deflate":
            # RFC 9110 "deflate" is zlib-wrapped; some servers send raw deflate.
            try:
                return _inflate(body, zlib.MAX_WBITS, members=False)
            except zlib.error:
                return _inflate(body, -zlib.MAX_WBITS, members=False)
        if coding == "br":
            return _unbrotli(body)
    except (zlib.error, brotli.error):
        raise UpstreamError("The response body could not be decoded") from None
    raise UnsupportedEncodingError()


def _inflate(data: bytes, wbits: int, *, members: bool) -> bytes:
    out = bytearray()
    while True:
        decompressor = zlib.decompressobj(wbits)
        pending = data
        while pending:
            out += decompressor.decompress(
                pending, MAX_DECODED_BODY_BYTES + 1 - len(out)
            )
            if len(out) > MAX_DECODED_BODY_BYTES:
                raise ResponseTooLargeError()
            pending = decompressor.unconsumed_tail
        out += decompressor.flush()
        if len(out) > MAX_DECODED_BODY_BYTES:
            raise ResponseTooLargeError()
        if not decompressor.eof:
            raise zlib.error("truncated stream")
        data = decompressor.unused_data
        if not (members and data):
            return bytes(out)


def _unbrotli(data: bytes) -> bytes:
    decompressor = brotli.Decompressor()
    out = bytearray(
        decompressor.process(data, output_buffer_limit=MAX_DECODED_BODY_BYTES + 1)
    )
    while (
        len(out) <= MAX_DECODED_BODY_BYTES and not decompressor.can_accept_more_data()
    ):
        out += decompressor.process(
            b"", output_buffer_limit=MAX_DECODED_BODY_BYTES + 1 - len(out)
        )
    if len(out) > MAX_DECODED_BODY_BYTES:
        raise ResponseTooLargeError()
    if not decompressor.is_finished():
        raise brotli.error("truncated stream")
    return bytes(out)
