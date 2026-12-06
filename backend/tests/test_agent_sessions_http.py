"""Agent Sessions outbound transport (T5, ``agent_sessions._http``).

Each test protects one contract from docs/designs/agent-home-base.md:
Invariant 1 (no secret in errors or logs, D14), Invariant 2 (URL rules, D8),
Invariant 3 (public destinations only, pinned IP, no redirects, D19, D6) and
the D11/D15 rules for size and headers.

The "local HTTPS twin" is a real TLS server on 127.0.0.1 with a certificate
for ``api.example.test`` issued by a throwaway CA generated here. The stub
resolver answers with a public address (93.184.216.34, never contacted), so
the D19 check runs for real; the test network backend then records which
address the transport dialed and connects that dial to the twin instead.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import ssl
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpcore
import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app.services.agent_sessions import _http
from app.services.agent_sessions import service as broker

HOST = "api.example.test"
PUBLIC_IP = "93.184.216.34"
SECRET = "sk_live_" + "Q7x9" * 8  # 40 characters
QUERY_SECRET = "qs-private-token-123"
URL = f"https://{HOST}/v1/items?api_token={QUERY_SECRET}"
BEARER = _http.AuthConfig(style="bearer")
MiB = 1024 * 1024


# ------------------------------------------------------------ TLS twin ------


def _name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _key_usage(*, ca: bool) -> x509.KeyUsage:
    return x509.KeyUsage(
        digital_signature=True,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        key_cert_sign=ca,
        crl_sign=ca,
        encipher_only=False,
        decipher_only=False,
    )


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    """A CA the client trusts, and server certificates for two hostnames."""
    now = datetime.now(timezone.utc)
    directory = tmp_path_factory.mktemp("pki")
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(_name("Forge test CA"))
        .issuer_name(_name("Forge test CA"))
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(_key_usage(ca=True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    ca_path = directory / "ca.pem"
    ca_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))

    servers = {}
    for hostname in (HOST, "other.example.test"):
        key = ec.generate_private_key(ec.SECP256R1())
        cert = (
            x509.CertificateBuilder()
            .subject_name(_name(hostname))
            .issuer_name(ca_cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(_key_usage(ca=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
            )
            .sign(ca_key, hashes.SHA256())
        )
        cert_path = directory / f"{hostname}.pem"
        key_path = directory / f"{hostname}.key"
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        servers[hostname] = (cert_path, key_path)
    return ca_path, servers


@pytest.fixture
def client_ssl(pki):
    ca_path, _ = pki
    return ssl.create_default_context(cafile=str(ca_path))


@dataclass
class Received:
    method: str
    target: str
    headers: list[tuple[str, str]]

    def header(self, name: str) -> list[str]:
        return [v for n, v in self.headers if n.lower() == name.lower()]


@dataclass
class Twin:
    port: int
    requests: list[Received] = field(default_factory=list)
    sni: list[str | None] = field(default_factory=list)
    reply: object = None  # async (writer) -> None


async def _ok(writer):
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nX-Upstream: yes\r\n\r\nok")


@pytest.fixture
async def start_twin(pki):
    """Starts a TLS server on 127.0.0.1 presenting the certificate for
    ``cert_for``; ``twin.reply`` decides what it answers."""
    _, servers = pki
    started: list[tuple[asyncio.Server, set[asyncio.Task]]] = []

    async def start(cert_for: str = HOST, reply=_ok) -> Twin:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*servers[cert_for])
        twin = Twin(port=0, reply=reply)
        context.sni_callback = lambda _sock, name, _ctx: twin.sni.append(name)
        handlers: set[asyncio.Task] = set()

        async def handle(reader, writer):
            handlers.add(asyncio.current_task())
            try:
                head = await reader.readuntil(b"\r\n\r\n")
                lines = head.decode("latin-1").split("\r\n")
                method, target, _ = lines[0].split(" ", 2)
                headers = [tuple(line.split(": ", 1)) for line in lines[1:] if line]
                twin.requests.append(Received(method, target, headers))
                await twin.reply(writer)
                await writer.drain()
                writer.close()  # flushes, unlike abort()
                await asyncio.wait_for(writer.wait_closed(), 5)
            except (ConnectionError, ssl.SSLError, asyncio.IncompleteReadError, TimeoutError):
                pass
            finally:
                if not writer.transport.is_closing():
                    writer.transport.abort()

        server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=context)
        twin.port = server.sockets[0].getsockname()[1]
        started.append((server, handlers))
        return twin

    yield start
    for server, handlers in started:
        for task in handlers:
            task.cancel()
        server.close()
        await asyncio.wait_for(server.wait_closed(), 5)


class Resolver:
    def __init__(self, *addresses: str, delay: float = 0) -> None:
        self.addresses = list(addresses)
        self.delay = delay
        self.calls: list[str] = []

    async def __call__(self, host: str) -> list[str]:
        self.calls.append(host)
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.addresses


class TwinBackend(httpcore.AsyncNetworkBackend):
    """Records every (address, port) the transport dials, then connects the
    dial to the twin. ``refuse`` makes dials to those addresses fail."""

    def __init__(self, port: int, refuse: tuple[str, ...] = ()) -> None:
        self.port = port
        self.refuse = refuse
        self.dialed: list[tuple[str, int]] = []
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.dialed.append((host, port))
        if host in self.refuse:
            raise httpcore.ConnectError("refused")
        return await self._inner.connect_tcp("127.0.0.1", self.port, timeout=timeout)

    async def connect_unix_socket(self, *args, **kwargs):
        raise NotImplementedError

    async def sleep(self, seconds):
        await self._inner.sleep(seconds)


class ExplodingBackend(TwinBackend):
    """A library failure whose text quotes the secret and the query string,
    like h11's "Illegal header value" error does (eng review D14)."""

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.dialed.append((host, port))
        raise httpcore.ConnectError(f"boom Authorization: Bearer {SECRET} GET {URL}")


async def _send(twin: Twin | None, client_ssl, **overrides):
    resolver = overrides.pop("resolver", Resolver(PUBLIC_IP))
    backend = overrides.pop("network_backend", TwinBackend(twin.port if twin else 1))
    kwargs = dict(
        method="GET",
        url=URL,
        expected_host=HOST,
        auth=BEARER,
        secret_value=SECRET,
        resolver=resolver,
        network_backend=backend,
        ssl_context=client_ssl,
        connect_timeout=2.0,
        total_timeout=5.0,
    )
    kwargs.update(overrides)
    return await _http.send(**kwargs), resolver, backend


def _assert_no_leak(error: BaseException) -> None:
    """D14: neither the error nor anything chained to it carries the secret
    or the query string."""
    assert error.__cause__ is None
    assert error.__context__ is None
    text = "".join(traceback.format_exception(error)) + repr(error) + str(error)
    for needle in (SECRET, QUERY_SECRET, SECRET[:12]):
        assert needle not in text


# -------------------------------------------------------- URL rules (D8) ----


@pytest.mark.parametrize(
    ("url", "target", "path"),
    [
        ("https://API.Example.Test./v1/items", "/v1/items", "/v1/items"),
        (f"https://{HOST}:443/x?page=2", "/x?page=2", "/x"),
        (f"HTTPS://{HOST}", "/", "/"),
        (f"https://{HOST}/repos/o/r?access_token={QUERY_SECRET}", f"/repos/o/r?access_token={QUERY_SECRET}", "/repos/o/r"),
        # The fragment never reaches the network; the host is still api.example.test.
        (f"https://{HOST}#@evil.example/", "/", "/"),
        # A path that looks like an authority stays a path on the granted host.
        (f"https://{HOST}//evil.example/x", "//evil.example/x", "//evil.example/x"),
    ],
)
def test_accepted_urls_keep_the_granted_host_and_record_no_query(url, target, path):
    parsed = _http.parse_url(url, HOST)
    assert (parsed.host, parsed.target, parsed.path) == (HOST, target, path)


@pytest.mark.parametrize(
    ("url", "error"),
    [
        (f"https://{HOST}@evil.example/", broker.InvalidRequestError),  # userinfo trick
        (f"https://user:pass@{HOST}/", broker.InvalidRequestError),  # userinfo even on the right host
        ("https://evil.example\\@api.example.test/", broker.InvalidRequestError),  # backslash trick
        ("https://аpi.example.test/", broker.HostNotAllowedError),  # Cyrillic "а" look-alike
        ("https://93.184.216.34/", broker.InvalidRequestError),  # IP literal
        ("https://[2606:4700::1111]/", broker.InvalidRequestError),  # IPv6 literal
        (f"https://{HOST}:8443/", broker.InvalidRequestError),  # non-443 port
        (f"http://{HOST}/", broker.InvalidRequestError),  # plain http
        (f"wss://{HOST}/", broker.InvalidRequestError),
        (f"//{HOST}/", broker.InvalidRequestError),  # scheme-relative
        (f"https:///{HOST}/", broker.InvalidRequestError),  # empty authority
        ("https://evil.example/", broker.HostNotAllowedError),
        (f"https://{HOST}.evil.example/", broker.HostNotAllowedError),  # suffix trick
        ("https://example.test/", broker.HostNotAllowedError),  # parent domain
        ("https://0x5d.0xb8.0xd8.0x22/", broker.HostNotAllowedError),  # hex IPv4 spelled as a name
        (f" https://{HOST}/", broker.InvalidRequestError),
        (f"https://{HOST}/a\r\nHost: evil.example", broker.InvalidRequestError),  # header injection
        (f"https://{HOST}/a b", broker.InvalidRequestError),
        ("", broker.InvalidRequestError),
    ],
)
def test_bypass_urls_are_refused(url, error):
    with pytest.raises(error) as caught:
        _http.parse_url(url, HOST)
    assert caught.value.code == ("host_not_allowed" if error is broker.HostNotAllowedError else "invalid_request")


def test_parse_errors_do_not_echo_the_query_string():
    with pytest.raises(broker.InvalidRequestError) as caught:
        _http.parse_url(f"https://{HOST}:99999/?api_token={QUERY_SECRET}", HOST)
    _assert_no_leak(caught.value)


# ------------------------------------------------- destinations (D19) -------


@pytest.mark.parametrize(
    "addresses",
    [
        ["127.0.0.1"],
        ["169.254.169.254"],  # cloud metadata
        ["10.0.0.1"],
        ["100.64.0.1"],  # CGNAT / Tailscale
        ["0.0.0.0"],
        ["::1"],
        ["fc00::1"],  # IPv6 ULA
        ["fe80::1%eth0"],  # link-local with zone
        ["::ffff:127.0.0.1"],  # IPv4-mapped loopback
        ["64:ff9b::a00:1"],  # NAT64 of 10.0.0.1
        ["224.0.0.1"],  # multicast (Python calls it global)
        [PUBLIC_IP, "10.0.0.1"],  # one bad address taints the answer
        ["not-an-address"],
    ],
)
async def test_any_non_public_address_blocks_the_call(addresses, client_ssl):
    resolver = Resolver(*addresses)
    backend = TwinBackend(1)
    with pytest.raises(_http.DestinationBlockedError) as caught:
        await _send(None, client_ssl, resolver=resolver, network_backend=backend)
    assert caught.value.code == "destination_blocked"
    assert backend.dialed == []
    _assert_no_leak(caught.value)


@pytest.mark.parametrize(
    ("address", "public"),
    [
        # IPv4-mapped IPv6 is judged by the IPv4 address it carries (D19),
        # whatever the running Python's ipaddress tables say about ::ffff:0:0/96.
        ("::ffff:93.184.216.34", True),
        ("::ffff:127.0.0.1", False),
        ("::ffff:10.0.0.1", False),
        ("64:ff9b::5db8:d822", True),  # NAT64 of 93.184.216.34
        ("64:ff9b::a9fe:a9fe", False),  # NAT64 of 169.254.169.254
        # IPv4-compatible (deprecated ::/96) is judged the same way, and the
        # deprecated site-local fec0::/10 is never public; Python's tables
        # call both global.
        ("::127.0.0.1", False),
        ("::10.0.0.1", False),
        ("::93.184.216.34", True),
        ("fec0::1", False),
        ("feff::1", False),
        (PUBLIC_IP, True),
        ("2606:4700::1111", True),
    ],
)
def test_embedded_ipv4_addresses_are_judged_by_the_ipv4_address(address, public):
    assert _http.is_public_address(address) is public


async def test_pinned_backend_dials_nothing_but_the_granted_origin():
    backend = TwinBackend(1)
    pinned = _http._PinnedBackend(HOST, [PUBLIC_IP], backend)
    for host, port in (("evil.example", 443), (HOST, 8443), (PUBLIC_IP, 443)):
        with pytest.raises(httpcore.ConnectError):
            await pinned.connect_tcp(host, port)
    assert backend.dialed == []


async def test_resolves_once_and_connects_only_to_the_checked_address(start_twin, client_ssl):
    twin = await start_twin()
    response, resolver, backend = await _send(twin, client_ssl)

    assert resolver.calls == [HOST]
    assert backend.dialed == [(PUBLIC_IP, 443)]
    assert twin.sni == [HOST]  # TLS speaks to the hostname, not the IP
    assert response.status_code == 200
    assert response.body == b"ok"
    assert ("X-Upstream", "yes") in response.headers
    assert response.path == "/v1/items"
    assert response.duration_ms >= 0
    assert SECRET not in repr(response)


async def test_falls_back_only_to_other_checked_addresses(start_twin, client_ssl):
    twin = await start_twin()
    other_public = "2606:4700::1111"
    backend = TwinBackend(twin.port, refuse=(PUBLIC_IP,))
    response, _, _ = await _send(
        twin, client_ssl, resolver=Resolver(PUBLIC_IP, other_public), network_backend=backend
    )
    assert response.status_code == 200
    assert backend.dialed == [(PUBLIC_IP, 443), (other_public, 443)]


async def test_tls_certificate_is_verified_against_the_hostname(start_twin, client_ssl):
    twin = await start_twin(cert_for="other.example.test")
    with pytest.raises(_http.UpstreamError) as caught:
        await _send(twin, client_ssl)
    assert caught.value.code == "upstream_error"
    _assert_no_leak(caught.value)


async def test_production_trust_store_rejects_an_unknown_ca(start_twin):
    """The default SSL context (no seam) verifies certificates."""
    twin = await start_twin()
    with pytest.raises(_http.UpstreamError):
        await _send(twin, None)


async def test_redirects_are_returned_not_followed(start_twin, client_ssl):
    async def redirect(writer):
        writer.write(
            b"HTTP/1.1 302 Found\r\nLocation: https://evil.example/steal\r\nContent-Length: 0\r\n\r\n"
        )

    twin = await start_twin(reply=redirect)
    response, resolver, backend = await _send(twin, client_ssl)
    assert response.status_code == 302
    assert ("Location", "https://evil.example/steal") in response.headers
    assert len(twin.requests) == 1
    assert resolver.calls == [HOST]
    assert backend.dialed == [(PUBLIC_IP, 443)]


# ---------------------------------------------------- timeouts and size -----


async def test_hanging_server_fails_with_upstream_timeout(start_twin, client_ssl):
    async def hang(writer):
        await asyncio.sleep(3600)

    twin = await start_twin(reply=hang)
    started = time.monotonic()
    with pytest.raises(_http.UpstreamTimeoutError) as caught:
        await _send(twin, client_ssl, total_timeout=0.5)
    assert time.monotonic() - started < 3
    assert caught.value.code == "upstream_timeout"
    _assert_no_leak(caught.value)


async def test_slow_dns_counts_against_the_total_timeout(client_ssl):
    with pytest.raises(_http.UpstreamTimeoutError):
        await _send(None, client_ssl, resolver=Resolver(PUBLIC_IP, delay=10), total_timeout=0.3)


def test_production_timeouts_match_d6():
    assert (_http.CONNECT_TIMEOUT_SECONDS, _http.TOTAL_TIMEOUT_SECONDS) == (10.0, 30.0)
    assert _http.MAX_RAW_BODY_BYTES == 10 * MiB


async def _stream_body(writer, size: int) -> None:
    """Close-delimited body (no Content-Length), so only counting can stop it."""
    writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n")
    chunk = b"x" * MiB
    remaining = size
    while remaining:
        part = chunk[: min(MiB, remaining)]
        writer.write(part)
        await writer.drain()
        remaining -= len(part)


async def test_body_over_10_mib_fails_while_streaming(start_twin, client_ssl):
    async def too_big(writer):
        await _stream_body(writer, 10 * MiB + 1)

    twin = await start_twin(reply=too_big)
    with pytest.raises(_http.ResponseTooLargeError) as caught:
        await _send(twin, client_ssl)
    assert caught.value.code == "response_too_large"


async def test_body_of_exactly_10_mib_is_returned(start_twin, client_ssl):
    async def at_limit(writer):
        await _stream_body(writer, 10 * MiB)

    twin = await start_twin(reply=at_limit)
    response, _, _ = await _send(twin, client_ssl)
    assert len(response.body) == 10 * MiB


async def test_declared_length_over_10_mib_fails_before_reading(start_twin, client_ssl):
    async def declared(writer):
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 20000000\r\n\r\nxx")

    twin = await start_twin(reply=declared)
    with pytest.raises(_http.ResponseTooLargeError):
        await _send(twin, client_ssl)


async def test_raw_body_is_returned_still_encoded(start_twin, client_ssl):
    """Decompression is _scrub's job (T6): the transport hands over the
    bytes exactly as received, Content-Encoding included."""
    import gzip

    payload = gzip.compress(b'{"ok": true}')

    async def gzipped(writer):
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: "
            + str(len(payload)).encode()
            + b"\r\n\r\n"
            + payload
        )

    twin = await start_twin(reply=gzipped)
    response, _, _ = await _send(twin, client_ssl)
    assert response.body == payload
    assert ("Content-Encoding", "gzip") in response.headers


# ------------------------------------------------------- headers (D15) ------


async def test_forge_sets_host_and_accept_encoding(start_twin, client_ssl):
    twin = await start_twin()
    await _send(
        twin,
        client_ssl,
        method="POST",
        url="https://API.Example.Test.:443/v1/items?page=2",
        headers={"X-Custom": "1", "User-Agent": "agent/1.0", "Content-Type": "application/json"},
        content=b'{"a": 1}',
    )
    (request,) = twin.requests
    assert request.method == "POST"
    assert request.target == "/v1/items?page=2"
    assert request.header("Host") == [HOST]
    assert request.header("Accept-Encoding") == ["gzip, deflate, br"]
    assert request.header("X-Custom") == ["1"]
    assert request.header("User-Agent") == ["agent/1.0"]
    assert request.header("Content-Length") == ["8"]


@pytest.mark.parametrize(
    "name",
    [
        "Host",
        "host",
        "Accept-Encoding",
        "Connection",
        "Keep-Alive",
        "TE",
        "Trailer",
        "Upgrade",
        "Proxy-Authorization",
        "Proxy-Connection",
        "Transfer-Encoding",
        "Content-Length",
        "X-Forwarded-For",
        "X-Forwarded-Host",
        "Forwarded",
        # A POST grant must not act as another method on APIs that honour
        # method-override headers (Google APIs, Laravel, Express).
        "X-HTTP-Method-Override",
        "X-HTTP-Method",
        "X-Method-Override",
        "Authorization",  # collides with the bearer auth header
        "AUTHORIZATION",
    ],
)
async def test_agent_cannot_send_forge_controlled_or_auth_headers(name, client_ssl):
    resolver = Resolver(PUBLIC_IP)
    with pytest.raises(broker.InvalidRequestError) as caught:
        await _send(None, client_ssl, headers={name: "evil.example"}, resolver=resolver)
    assert resolver.calls == []  # refused before anything touched the network
    assert "evil.example" not in caught.value.message


async def test_agent_header_colliding_with_a_custom_auth_header_is_refused(client_ssl):
    resolver = Resolver(PUBLIC_IP)
    with pytest.raises(broker.InvalidRequestError):
        await _send(
            None,
            client_ssl,
            auth=_http.AuthConfig(style="header", header_name="X-Api-Key"),
            headers={"x-api-key": "mine"},
            resolver=resolver,
        )
    assert resolver.calls == []


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("Bad Name", "1"),
        ("X-Ok\r\nHost", "1"),
        ("", "1"),
        ("X-Ok", "a\r\nHost: evil.example"),
        ("X-Ok", "a\nb"),
        ("X-Ok", "a\x00b"),
        ("X-Ok", " leading"),
        ("X-Ok", "trailing "),
        ("X-Ok", "café"),
        ("X-Ok", 5),
    ],
)
async def test_agent_headers_must_match_http_grammar(name, value, client_ssl):
    resolver = Resolver(PUBLIC_IP)
    with pytest.raises(broker.InvalidRequestError) as caught:
        await _send(None, client_ssl, headers={name: value}, resolver=resolver)
    assert resolver.calls == []
    assert "evil.example" not in caught.value.message


# ------------------------------------------------------ auth styles (D14) ---


@pytest.mark.parametrize(
    ("auth", "name", "value"),
    [
        (_http.AuthConfig(style="bearer"), "Authorization", f"Bearer {SECRET}"),
        (_http.AuthConfig(style="header", header_name="X-Api-Key"), "X-Api-Key", SECRET),
        (
            _http.AuthConfig(style="basic", basic_role="username"),
            "Authorization",
            "Basic " + base64.b64encode(f"{SECRET}:".encode()).decode(),
        ),
        (
            _http.AuthConfig(style="basic", basic_role="password", basic_username="forge-bot"),
            "Authorization",
            "Basic " + base64.b64encode(f"forge-bot:{SECRET}".encode()).decode(),
        ),
    ],
)
async def test_each_auth_style_reaches_the_server_as_configured(auth, name, value, start_twin, client_ssl):
    twin = await start_twin()
    await _send(twin, client_ssl, auth=auth)
    (request,) = twin.requests
    assert request.header(name) == [value]
    # Exactly one credential on the wire.
    assert len(request.header("Authorization")) == (1 if name == "Authorization" else 0)


@pytest.mark.parametrize(
    ("auth", "secret"),
    [
        (BEARER, SECRET + "\n"),
        (BEARER, SECRET[:10] + "\r\n" + SECRET[10:]),
        (BEARER, SECRET + "\x00"),
        (BEARER, SECRET + " "),  # pasted with a trailing space
        (BEARER, SECRET + "é"),  # not ASCII
        (_http.AuthConfig(style="header", header_name="X-Api-Key"), SECRET + "\n"),
        (_http.AuthConfig(style="basic", basic_role="username"), SECRET + "\n"),
        (_http.AuthConfig(style="basic", basic_role="password", basic_username="bot"), SECRET + "\n"),
        (_http.AuthConfig(style="basic", basic_role="username"), "user:" + SECRET),  # ':' in a username
        (_http.AuthConfig(style="basic", basic_role="password", basic_username="a:b"), SECRET),
        (_http.AuthConfig(style="basic", basic_role="password", basic_username=None), SECRET),
        (_http.AuthConfig(style="basic"), SECRET),  # no role
        (_http.AuthConfig(style="header", header_name="Host"), SECRET),
        (_http.AuthConfig(style="header", header_name="X-Forwarded-For"), SECRET),
        (_http.AuthConfig(style="header", header_name="Bad Name"), SECRET),
        (_http.AuthConfig(style="header", header_name=None), SECRET),
        (_http.AuthConfig(style="query"), SECRET),  # unsupported in v1
    ],
)
async def test_unsendable_secret_or_config_is_refused_before_connecting(auth, secret, client_ssl):
    resolver = Resolver(PUBLIC_IP)
    backend = TwinBackend(1)
    with pytest.raises(_http.SecretNotSendableError) as caught:
        await _send(None, client_ssl, auth=auth, secret_value=secret, resolver=resolver, network_backend=backend)
    assert caught.value.code == "not_grantable"
    assert resolver.calls == [] and backend.dialed == []
    _assert_no_leak(caught.value)


# ------------------------------------------- errors and logs (Invariant 1) --


async def test_transport_error_text_never_reaches_the_raised_error(client_ssl):
    with pytest.raises(_http.UpstreamError) as caught:
        await _send(None, client_ssl, network_backend=ExplodingBackend(1))
    assert caught.value.code == "upstream_error"
    _assert_no_leak(caught.value)


async def test_resolver_failure_is_generic(client_ssl):
    class Failing(Resolver):
        async def __call__(self, host):
            raise OSError(f"cannot resolve {host} for {SECRET} {QUERY_SECRET}")

    with pytest.raises(_http.UpstreamError) as caught:
        await _send(None, client_ssl, resolver=Failing())
    _assert_no_leak(caught.value)


async def test_malformed_upstream_response_is_generic(start_twin, client_ssl):
    async def garbage(writer):
        writer.write(f"NOT-HTTP {SECRET}\r\n\r\n".encode())

    twin = await start_twin(reply=garbage)
    with pytest.raises(_http.UpstreamError) as caught:
        await _send(twin, client_ssl)
    _assert_no_leak(caught.value)


async def test_library_logs_are_dropped_during_a_call_only(start_twin, client_ssl, caplog):
    caplog.set_level(logging.DEBUG)
    twin = await start_twin()
    await _send(twin, client_ssl)
    library = [r for r in caplog.records if r.name.split(".")[0] in ("httpx", "httpcore")]
    assert library == []
    assert SECRET not in caplog.text and QUERY_SECRET not in caplog.text

    # Other httpx users keep their logs: the filter is scoped to broker calls.
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(204))) as client:
        await client.get("https://elsewhere.example/")
    assert any(r.name == "httpx" for r in caplog.records)


async def test_invalid_method_and_body_are_refused(client_ssl):
    with pytest.raises(broker.InvalidRequestError):
        await _send(None, client_ssl, method="GET /x HTTP/1.1\r\n")
    with pytest.raises(broker.InvalidRequestError):
        await _send(None, client_ssl, method="POST", content="not bytes")

