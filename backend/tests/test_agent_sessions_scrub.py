"""Response scrubbing (T6): Invariant 1's best-effort redaction, D11 size
limits and D15 encoding rules. Pure function tests over ``RawResponse``; the
end-to-end path through a local HTTPS twin is in test_agent_sessions_call.py.
"""

from __future__ import annotations

import base64
import gzip
import json
import re
import zlib
from urllib.parse import quote, quote_plus

import brotli
import pytest

from app.services.agent_sessions._http import (
    AuthConfig,
    RawResponse,
    ResponseTooLargeError,
    UpstreamError,
)
from app.services.agent_sessions._scrub import (
    MAX_RETURNED_BODY_BYTES,
    UnsupportedEncodingError,
    redaction_forms,
    scrub,
)

# Characters that change under every encoding (/, +, =, &, ?, #).
VALUE = "sk/live+Qx7=Zr&Mn?Kp#Wd42"
SECRET_ID = "s1"
MARK = b"[REDACTED:s1]"
BEARER = AuthConfig(style="bearer")
BASIC_PASSWORD = AuthConfig(
    style="basic", basic_role="password", basic_username="ci-bot"
)


def _raw(body: bytes = b"", headers=(), status: int = 200) -> RawResponse:
    return RawResponse(
        status_code=status, headers=tuple(headers), body=body, duration_ms=5, path="/x"
    )


def _scrub(raw: RawResponse, auth: AuthConfig = BEARER):
    return scrub(raw, secret_id=SECRET_ID, secret_value=VALUE, auth=auth)


def _header(result, name):
    return [v for n, v in result.headers if n.lower() == name.lower()]


_RAW = VALUE.encode()
_FORMS = {
    "raw": _RAW,
    "base64": base64.b64encode(_RAW),
    "base64-unpadded": base64.b64encode(_RAW).rstrip(b"="),
    "base64url": base64.urlsafe_b64encode(_RAW),
    "url-encoded": quote(VALUE, safe="").encode(),
    "url-encoded-lowercase-escapes": re.sub(
        r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), quote(VALUE, safe="")
    ).encode(),
    "form-encoded": quote_plus(VALUE, safe="").encode(),
    "hex": _RAW.hex().encode(),
    "HEX": _RAW.hex().upper().encode(),
}


@pytest.mark.parametrize("form", list(_FORMS), ids=list(_FORMS))
def test_every_known_form_of_the_key_is_redacted_in_the_body(form):
    body = b'{"echo": "' + _FORMS[form] + b'", "ok": true}'
    result = _scrub(_raw(body))
    assert _FORMS[form] not in result.body
    assert result.body == b'{"echo": "' + MARK + b'", "ok": true}'
    assert result.redactions == 1


# A value with the characters the forms below treat differently: JSON escapes
# " and \ (and some encoders /), encodeURIComponent leaves !*'() alone.
_ODD_VALUE = 'sk/live"(Qx7)!Zr*Mn\'Kp\\Wd42'
_ODD_FORMS = {
    "json-escaped": json.dumps(_ODD_VALUE)[1:-1],
    "json-escaped-slashes": json.dumps(_ODD_VALUE)[1:-1].replace("/", "\\/"),
    "encodeURIComponent": quote(_ODD_VALUE, safe="-_.!~*'()"),
}


@pytest.mark.parametrize("form", list(_ODD_FORMS), ids=list(_ODD_FORMS))
def test_json_escaped_and_js_uri_component_forms_are_redacted(form):
    encoded = _ODD_FORMS[form].encode()
    assert encoded != _ODD_VALUE.encode()
    result = scrub(
        _raw(b'{"echo": "' + encoded + b'"}'),
        secret_id=SECRET_ID,
        secret_value=_ODD_VALUE,
        auth=BEARER,
    )
    assert encoded not in result.body
    assert result.body == b'{"echo": "' + MARK + b'"}'


def test_basic_auth_user_pass_pair_is_redacted_as_sent():
    sent = base64.b64encode(f"ci-bot:{VALUE}".encode())
    assert sent in redaction_forms(VALUE, BASIC_PASSWORD)
    result = _scrub(_raw(b"you sent Basic " + sent), BASIC_PASSWORD)
    assert sent not in result.body and MARK in result.body


def test_credential_and_hop_by_hop_headers_are_dropped_and_values_redacted():
    header_auth = AuthConfig(style="header", header_name="X-Api-Key")
    raw = _raw(
        b"{}",
        headers=[
            ("Set-Cookie", "session=abc"),
            ("Authorization", "Bearer something"),
            ("x-api-key", "echoed"),
            ("Connection", "keep-alive"),
            ("Transfer-Encoding", "chunked"),
            ("X-Debug", f"token={VALUE}"),
            (f"X-{VALUE}", "named with the key"),
            ("Content-Type", "application/json"),
        ],
    )
    result = scrub(raw, secret_id=SECRET_ID, secret_value=VALUE, auth=header_auth)
    names = {n.lower() for n, _ in result.headers}
    assert names == {"x-debug", "content-type", "content-length"}
    assert _header(result, "X-Debug") == [f"token={MARK.decode()}"]
    assert result.redactions == 2  # the X-Debug value and the header named with the key


@pytest.mark.parametrize(
    ("coding", "encode"),
    [
        ("gzip", gzip.compress),
        ("x-gzip", gzip.compress),
        ("deflate", zlib.compress),
        ("deflate", lambda b: zlib.compress(b, wbits=-zlib.MAX_WBITS)),
        ("br", brotli.compress),
        ("GZIP", gzip.compress),
    ],
    ids=["gzip", "x-gzip", "deflate-zlib", "deflate-raw", "br", "case"],
)
def test_compressed_bodies_are_decoded_then_redacted(coding, encode):
    plain = b"key is " + _RAW + b" and base64 " + base64.b64encode(_RAW)
    raw = _raw(
        encode(plain), headers=[("Content-Encoding", coding), ("Content-Length", "123")]
    )
    result = _scrub(raw)
    assert result.body == b"key is " + MARK + b" and base64 " + MARK
    assert _header(result, "Content-Encoding") == []
    assert _header(result, "Content-Length") == [str(len(result.body))]


def test_multi_member_gzip_is_fully_decoded():
    raw = _raw(
        gzip.compress(b"part one ") + gzip.compress(_RAW),
        headers=[("Content-Encoding", "gzip")],
    )
    assert _scrub(raw).body == b"part one " + MARK


@pytest.mark.parametrize(
    "headers",
    [
        [("Content-Encoding", "gzip, br")],
        [("Content-Encoding", "gzip"), ("Content-Encoding", "gzip")],
        [("Content-Encoding", "compress")],
        [("Content-Encoding", "zstd")],
    ],
    ids=["stacked", "two-headers", "compress", "zstd"],
)
def test_unknown_or_stacked_encodings_fail_the_call(headers):
    with pytest.raises(UnsupportedEncodingError):
        _scrub(_raw(gzip.compress(_RAW), headers=headers))


@pytest.mark.parametrize("coding", ["gzip", "deflate", "br"])
@pytest.mark.parametrize("status", [200, 204, 304])
def test_an_empty_body_with_a_content_encoding_is_empty(coding, status):
    # HEAD responses, 204 and 304 keep Content-Encoding with no body.
    result = _scrub(_raw(b"", headers=[("Content-Encoding", coding)], status=status))
    assert result.body == b""
    assert result.status_code == status


def test_identity_encoding_is_plain():
    result = _scrub(_raw(_RAW, headers=[("Content-Encoding", "identity")]))
    assert result.body == MARK


@pytest.mark.parametrize(
    ("coding", "encode"),
    [("gzip", gzip.compress), ("deflate", zlib.compress), ("br", brotli.compress)],
)
def test_a_small_body_that_expands_past_10_mib_is_refused(coding, encode):
    bomb = encode(b"\0" * (10 * 1024 * 1024 + 1))
    assert len(bomb) < 64 * 1024
    with pytest.raises(ResponseTooLargeError):
        _scrub(_raw(bomb, headers=[("Content-Encoding", coding)]))


def test_exactly_10_mib_decoded_is_accepted():
    body = gzip.compress(b"a" * (10 * 1024 * 1024))
    result = _scrub(_raw(body, headers=[("Content-Encoding", "gzip")]))
    assert result.truncated and len(result.body) == MAX_RETURNED_BODY_BYTES


@pytest.mark.parametrize("coding", ["gzip", "deflate", "br"])
def test_a_corrupt_body_fails_without_echoing_it(coding):
    corrupt = b"\x1f\x8b\x08\x00" + _RAW
    with pytest.raises(UpstreamError) as exc:
        _scrub(_raw(corrupt, headers=[("Content-Encoding", coding)]))
    assert VALUE not in str(exc.value) and exc.value.__cause__ is None


def test_redaction_runs_on_the_full_body_before_truncation():
    """A key straddling the 1 MiB cut must not leave a usable prefix."""
    pad = b"a" * (MAX_RETURNED_BODY_BYTES - 6)
    result = _scrub(_raw(pad + _RAW + b"b" * MAX_RETURNED_BODY_BYTES))
    assert result.truncated
    assert len(result.body) == MAX_RETURNED_BODY_BYTES
    assert _header(result, "Content-Length") == [str(MAX_RETURNED_BODY_BYTES)]
    assert result.body.endswith(MARK[:6]) and _RAW[:6] not in result.body


def test_an_uncompressed_body_over_10_mib_is_refused():
    with pytest.raises(ResponseTooLargeError):
        _scrub(_raw(b"a" * (10 * 1024 * 1024 + 1)))
