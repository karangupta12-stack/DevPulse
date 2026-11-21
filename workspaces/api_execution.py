import base64
import http.client
import ipaddress
import json
import queue
import socket
import ssl
import threading
import time
from email.parser import BytesHeaderParser
from urllib.parse import parse_qsl, urlsplit

import httpx


MAX_TIMEOUT_SECONDS = 30
MAX_REQUEST_BODY_BYTES = 1024 * 1024
MAX_RESPONSE_BODY_BYTES = 1024 * 1024
MAX_HEADER_COUNT = 50
MAX_HEADER_BYTES = 16 * 1024
MAX_CONCURRENT_DNS_LOOKUPS = 4
IPV6_TRANSITION_NETWORKS = (
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("2002::/16"),
    ipaddress.ip_network("2001::/32"),
)
DISALLOWED_HEADERS = {
    "authorization",
    "cookie",
    "host",
    "proxy-authorization",
    "proxy-connection",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "content-length",
    "upgrade",
    "te",
    "trailer",
}
SENSITIVE_RESPONSE_HEADERS = {
    "authorization",
    "cookie",
    "proxy-authorization",
    "proxy-authenticate",
    "set-cookie",
    "www-authenticate",
}
SENSITIVE_HEADER_MARKERS = (
    "api-key",
    "apikey",
    "auth",
    "auth-token",
    "access-token",
    "client-secret",
    "cookie",
    "credential",
    "password",
    "secret",
    "session",
    "signature",
    "token",
)
SENSITIVE_QUERY_KEYS = {
    "access-token",
    "access_token",
    "api_key",
    "api-key",
    "apikey",
    "auth",
    "authorization",
    "client_secret",
    "client-secret",
    "password",
    "refresh_token",
    "secret",
    "secret_key",
    "signature",
    "token",
}
BLOCKED_METADATA_HOSTS = {
    "instance-data.ec2.internal",
    "metadata",
    "metadata.azure.internal",
    "metadata.google.internal",
    "metadata.google",
    "metadata.goog",
}
_dns_lookup_slots = threading.BoundedSemaphore(MAX_CONCURRENT_DNS_LOOKUPS)


class ExecutionValidationError(Exception):
    pass


class ExecutionTimeoutError(Exception):
    pass


class ExecutionConnectionError(Exception):
    pass


class _ResponseHeadersTooLarge(Exception):
    pass


def _parse_public_ip(address):
    try:
        parsed_address = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(parsed_address, ipaddress.IPv6Address):
        if parsed_address.ipv4_mapped:
            parsed_address = parsed_address.ipv4_mapped
        elif parsed_address.sixtofour or parsed_address.teredo or any(
            parsed_address in network for network in IPV6_TRANSITION_NETWORKS
        ):
            raise ExecutionValidationError("IPv6 transition destinations are blocked.")
    if (
        not parsed_address.is_global
        or parsed_address.is_private
        or parsed_address.is_loopback
        or parsed_address.is_link_local
        or parsed_address.is_multicast
        or parsed_address.is_reserved
        or parsed_address.is_unspecified
    ):
        raise ExecutionValidationError("Private or reserved network destinations are blocked.")
    return parsed_address


def validate_url(url):
    if (
        not isinstance(url, str)
        or not url
        or "\\" in url
        or any(char.isspace() for char in url)
    ):
        raise ExecutionValidationError("Enter a valid HTTP or HTTPS URL.")
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ExecutionValidationError("Enter a valid HTTP or HTTPS URL.") from exc

    if parsed.scheme.lower() not in {"http", "https"} or not hostname:
        raise ExecutionValidationError("Only HTTP and HTTPS URLs are allowed.")
    if parsed.username is not None or parsed.password is not None:
        raise ExecutionValidationError("Credentials must not be included in the URL.")
    if parsed.fragment:
        raise ExecutionValidationError("URL fragments are not allowed.")
    if "%" in hostname:
        raise ExecutionValidationError("Scoped IP addresses are not allowed.")
    _parse_public_ip(hostname)
    try:
        hostname = hostname.encode("idna").decode("ascii").lower().rstrip(".")
        if not hostname:
            raise ExecutionValidationError("Enter a valid HTTP or HTTPS URL.")
    except UnicodeError as exc:
        raise ExecutionValidationError("Enter a valid HTTP or HTTPS URL.") from exc
    if hostname in BLOCKED_METADATA_HOSTS:
        raise ExecutionValidationError("Cloud metadata destinations are blocked.")

    effective_port = port or (443 if parsed.scheme.lower() == "https" else 80)
    if effective_port not in {80, 443}:
        raise ExecutionValidationError("Only ports 80 and 443 are allowed.")
    for key, _ in parse_qsl(parsed.query, keep_blank_values=True):
        normalized_key = key.lower()
        if normalized_key in SENSITIVE_QUERY_KEYS or any(
            marker in normalized_key
            for marker in (
                "api-key",
                "apikey",
                "auth",
                "token",
                "secret",
                "password",
                "credential",
                "authorization",
                "session",
                "signature",
            )
        ):
            raise ExecutionValidationError(
                "Credentials must not be included in URL query parameters."
            )
    return parsed, hostname, effective_port


def _resolve_destination(hostname, port, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0 or not _dns_lookup_slots.acquire(timeout=max(0, remaining)):
        raise ExecutionTimeoutError

    result_queue = queue.Queue(maxsize=1)

    def resolve():
        try:
            result_queue.put(
                (
                    socket.getaddrinfo(
                        hostname,
                        port,
                        type=socket.SOCK_STREAM,
                        proto=socket.IPPROTO_TCP,
                    ),
                    None,
                )
            )
        except OSError as exc:
            result_queue.put((None, exc))
        finally:
            _dns_lookup_slots.release()

    worker = threading.Thread(target=resolve, daemon=True)
    try:
        worker.start()
    except RuntimeError as exc:
        _dns_lookup_slots.release()
        raise ExecutionConnectionError from exc
    try:
        records, error = result_queue.get(timeout=max(0, deadline - time.monotonic()))
    except queue.Empty as exc:
        raise ExecutionTimeoutError from exc
    if error:
        raise ExecutionConnectionError from error
    return records


def _public_address_records(hostname, port, deadline=None):
    if deadline is None:
        deadline = time.monotonic() + MAX_TIMEOUT_SECONDS
    records = _resolve_destination(hostname, port, deadline)
    addresses = []
    for record in records:
        address = record[4][0]
        try:
            parsed_address = _parse_public_ip(address)
        except ExecutionValidationError:
            raise
        if parsed_address is None:
            raise ExecutionValidationError("Destination resolved to an invalid IP address.")
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise ExecutionConnectionError
    return addresses


def _validate_headers(headers):
    if not isinstance(headers, dict) or len(headers) > MAX_HEADER_COUNT:
        raise ExecutionValidationError("Headers must be an object with at most 50 entries.")
    total_size = 0
    normalized = {}
    for name, value in headers.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise ExecutionValidationError("Header names and values must be strings.")
        try:
            name_bytes = name.encode("ascii")
            value_bytes = value.encode("latin-1")
        except UnicodeEncodeError as exc:
            raise ExecutionValidationError("Headers must contain valid HTTP characters.") from exc
        if (
            not name_bytes
            or any(
                char not in b"!#$%&'*+-.^_`|~0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
                for char in name_bytes
            )
            or any(byte < 32 and byte != 9 or byte == 127 for byte in value_bytes)
        ):
            raise ExecutionValidationError("Headers must contain valid HTTP characters.")
        if (
            name.lower() in DISALLOWED_HEADERS
            or name.lower().startswith("x-projectos-")
            or any(marker in name.lower() for marker in SENSITIVE_HEADER_MARKERS)
        ):
            raise ExecutionValidationError(f"The {name} header is not allowed.")
        total_size += len(name_bytes) + len(value_bytes) + 4
        normalized[name] = value
    if total_size > MAX_HEADER_BYTES:
        raise ExecutionValidationError("Request headers exceed the 16 KB limit.")
    return normalized


def _is_sensitive_header(name):
    normalized = name.lower()
    return normalized in SENSITIVE_RESPONSE_HEADERS or any(
        marker in normalized for marker in SENSITIVE_HEADER_MARKERS
    )


class _DeadlineFile:
    def __init__(self, file_obj, sock, deadline):
        self.file_obj = file_obj
        self.sock = sock
        self.deadline = deadline

    def _set_remaining_timeout(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("Request exceeded its 30 second deadline")
        self.sock.settimeout(remaining)

    def read(self, *args):
        self._set_remaining_timeout()
        return self.file_obj.read(*args)

    def readline(self, *args):
        self._set_remaining_timeout()
        return self.file_obj.readline(*args)

    def close(self):
        self.file_obj.close()

    def __getattr__(self, name):
        return getattr(self.file_obj, name)


class _DeadlineSocket:
    def __init__(self, sock, deadline):
        self.sock = sock
        self.deadline = deadline

    def _set_remaining_timeout(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("Request exceeded its 30 second deadline")
        self.sock.settimeout(remaining)

    def sendall(self, data):
        self._set_remaining_timeout()
        return self.sock.sendall(data)

    def makefile(self, mode):
        return _DeadlineFile(self.sock.makefile(mode), self.sock, self.deadline)

    def close(self):
        self.sock.close()

    def __getattr__(self, name):
        return getattr(self.sock, name)


class _BoundedHTTPResponse(http.client.HTTPResponse):
    def _read_status(self):
        line = str(self.fp.readline(8193), "iso-8859-1")
        if len(line) > 8192:
            raise _ResponseHeadersTooLarge
        if not line:
            raise http.client.RemoteDisconnected(
                "Remote end closed connection without response"
            )
        try:
            version, status, reason = line.split(None, 2)
        except ValueError:
            try:
                version, status = line.split(None, 1)
                reason = ""
            except ValueError as exc:
                raise http.client.BadStatusLine(line) from exc
        if not version.startswith("HTTP/"):
            raise http.client.BadStatusLine(line)
        try:
            status = int(status)
            if status < 100 or status > 999:
                raise http.client.BadStatusLine(line)
        except ValueError as exc:
            raise http.client.BadStatusLine(line) from exc
        return version, status, reason

    def begin(self):
        if self.headers is not None:
            return

        while True:
            version, status, reason = self._read_status()
            if status != http.client.CONTINUE:
                break
            self._read_headers_bounded()

        self.code = self.status = status
        self.reason = reason.strip()
        if version in ("HTTP/1.0", "HTTP/0.9"):
            self.version = 10
        elif version.startswith("HTTP/1."):
            self.version = 11
        else:
            raise http.client.UnknownProtocol(version)

        self.headers = self.msg = self._read_headers_bounded()
        transfer_encoding = self.headers.get("transfer-encoding", "")
        self.chunked = transfer_encoding.lower() == "chunked"
        self.chunk_left = None
        self.will_close = self._check_close()
        self.length = None
        length = self.headers.get("content-length")
        if length and not self.chunked:
            try:
                parsed_length = int(length)
                if parsed_length >= 0:
                    self.length = parsed_length
            except ValueError:
                pass
        if (
            status == http.client.NO_CONTENT
            or status == http.client.NOT_MODIFIED
            or 100 <= status < 200
            or self._method == "HEAD"
        ):
            self.length = 0
        if not self.will_close and not self.chunked and self.length is None:
            self.will_close = True

    def _read_headers_bounded(self):
        lines = []
        total = 0
        while True:
            line = self.fp.readline(8193)
            total += len(line)
            if len(line) > 8192 or total > MAX_HEADER_BYTES:
                raise _ResponseHeadersTooLarge
            if not line:
                raise http.client.RemoteDisconnected("Incomplete response headers")
            lines.append(line)
            if line in (b"\r\n", b"\n"):
                break
            if len(lines) > MAX_HEADER_COUNT:
                raise _ResponseHeadersTooLarge
        return BytesHeaderParser().parsebytes(b"".join(lines))


class _PinnedHTTPConnection(http.client.HTTPConnection):
    response_class = _BoundedHTTPResponse

    def __init__(self, hostname, port, address, timeout, deadline):
        super().__init__(hostname, port, timeout=timeout)
        self.address = address
        self.deadline = deadline

    def connect(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("Request exceeded its 30 second deadline")
        sock = socket.create_connection((self.address, self.port), remaining, self.source_address)
        self.sock = _DeadlineSocket(sock, self.deadline)


class _PinnedHTTPSConnection(_PinnedHTTPConnection):
    def __init__(self, hostname, port, address, timeout, deadline, context):
        super().__init__(hostname, port, address, timeout, deadline)
        self.context = context

    def connect(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("Request exceeded its 30 second deadline")
        raw_socket = socket.create_connection(
            (self.address, self.port), remaining, self.source_address
        )
        try:
            tls_socket = self.context.wrap_socket(
                raw_socket, server_hostname=self.host
            )
            self.sock = _DeadlineSocket(tls_socket, self.deadline)
        except BaseException:
            raw_socket.close()
            raise


class _PinnedHTTPTransport(httpx.BaseTransport):
    def __init__(self, parsed_url, hostname, port, addresses, deadline):
        self.parsed_url = parsed_url
        self.hostname = hostname
        self.port = port
        self.addresses = addresses
        self.deadline = deadline
        self.context = ssl.create_default_context()

    def handle_request(self, request):
        request_headers = request.headers.raw
        if (
            len(request_headers) > MAX_HEADER_COUNT
            or sum(len(name) + len(value) + 4 for name, value in request_headers)
            > MAX_HEADER_BYTES
            or any(
                b"\r" in name
                or b"\n" in name
                or b"\r" in value
                or b"\n" in value
                for name, value in request_headers
            )
        ):
            raise ExecutionValidationError("Request headers exceed the allowed limits.")
        scheme = self.parsed_url.scheme.lower()
        target = request.url.raw_path.decode("ascii")
        if not target:
            target = "/"
        timeout = MAX_TIMEOUT_SECONDS
        deadline = self.deadline
        last_error = None

        for address in self.addresses:
            connection_class = (
                _PinnedHTTPSConnection if scheme == "https" else _PinnedHTTPConnection
            )
            if scheme == "https":
                connection = connection_class(
                    self.hostname, self.port, address, timeout, deadline, self.context
                )
            else:
                connection = connection_class(
                    self.hostname, self.port, address, timeout, deadline
                )
            try:
                headers = {
                    key.decode("ascii"): value.decode("latin-1")
                    for key, value in request.headers.raw
                }
                connection.request(
                    request.method,
                    target,
                    body=request.content or None,
                    headers=headers,
                )
                response = connection.getresponse()
                response_headers = {
                    key.lower(): value
                    for key, value in response.getheaders()
                    if not _is_sensitive_header(key)
                }
                body = response.read(MAX_RESPONSE_BODY_BYTES + 1)
                truncated = len(body) > MAX_RESPONSE_BODY_BYTES
                if truncated:
                    body = body[:MAX_RESPONSE_BODY_BYTES]
                connection.close()
                result = httpx.Response(
                    status_code=response.status,
                    headers={
                        key: value
                        for key, value in response_headers.items()
                        if not _is_sensitive_header(key)
                    },
                    content=body,
                )
                result.extensions["api_workspace_truncated"] = truncated
                return result
            except _ResponseHeadersTooLarge:
                connection.close()
                raise
            except (socket.timeout, TimeoutError, httpx.TimeoutException) as exc:
                connection.close()
                raise ExecutionTimeoutError from exc
            except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
                connection.close()
                last_error = exc
        raise ExecutionConnectionError from last_error

    def close(self):
        return None


def _auth_header(auth_type, credentials):
    credentials = credentials or {}
    if auth_type == "BEARER":
        token = credentials.get("token", "")
        if token:
            if (
                not isinstance(token, str)
                or len(token) > 4096
                or any(ord(char) < 33 or ord(char) > 126 for char in token)
            ):
                raise ExecutionValidationError("Bearer credentials are invalid.")
            return f"Bearer {token}", [token]
    elif auth_type == "BASIC":
        username = credentials.get("username", "")
        password = credentials.get("password", "")
        if (
            not isinstance(username, str)
            or not isinstance(password, str)
            or len(username) > 4096
            or len(password) > 4096
        ):
            raise ExecutionValidationError("Basic credentials are invalid.")
        encoded = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
        return f"Basic {encoded}", [username, password, encoded]
    return None, []


def execute_request(api_request, credentials=None):
    started = time.monotonic()
    deadline = started + MAX_TIMEOUT_SECONDS
    parsed_url, hostname, port = validate_url(api_request.url)
    try:
        target_url = httpx.URL(api_request.url)
    except (httpx.InvalidURL, ValueError) as exc:
        raise ExecutionValidationError("Enter a valid HTTP or HTTPS URL.") from exc
    if (
        target_url.host.lower() != hostname
        or (target_url.port or (443 if target_url.scheme == "https" else 80)) != port
    ):
        raise ExecutionValidationError("The URL destination could not be safely validated.")
    addresses = _public_address_records(hostname, port, deadline)
    headers = _validate_headers(api_request.headers)
    body = None
    if api_request.body is not None:
        try:
            body = json.dumps(
                api_request.body, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
        except (TypeError, ValueError, UnicodeEncodeError) as exc:
            raise ExecutionValidationError("Request body must be valid JSON.") from exc
        if len(body) > MAX_REQUEST_BODY_BYTES:
            raise ExecutionValidationError("Request body exceeds the 1 MB limit.")
        headers.setdefault("Content-Type", "application/json")
    auth_value, secrets = _auth_header(api_request.auth_type, credentials)
    if auth_value:
        headers["Authorization"] = auth_value
    headers.setdefault("Accept-Encoding", "identity")
    transport = _PinnedHTTPTransport(
        parsed_url, hostname, port, addresses, deadline=deadline
    )
    try:
        with httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(MAX_TIMEOUT_SECONDS),
            trust_env=False,
            follow_redirects=False,
        ) as client:
            response = client.request(
                api_request.method,
                target_url,
                headers=headers,
                content=body,
            )
    except _ResponseHeadersTooLarge as exc:
        raise ExecutionConnectionError from exc
    except ExecutionTimeoutError:
        raise
    except ExecutionConnectionError:
        raise
    except (httpx.TimeoutException, socket.timeout, TimeoutError) as exc:
        raise ExecutionTimeoutError from exc
    except (httpx.RequestError, OSError, http.client.HTTPException, ssl.SSLError) as exc:
        raise ExecutionConnectionError from exc

    response_body = response.content.decode("utf-8", errors="replace")
    for secret in secrets:
        if secret:
            response_body = response_body.replace(secret, "[REDACTED]")
    if len(response_body.encode("utf-8")) > MAX_RESPONSE_BODY_BYTES:
        response_body = (
            response_body.encode("utf-8")[:MAX_RESPONSE_BODY_BYTES]
            .decode("utf-8", errors="ignore")
        )
        response.extensions["api_workspace_truncated"] = True
    response_headers = {}
    for key, value in response.headers.items():
        if key.lower() in SENSITIVE_RESPONSE_HEADERS:
            continue
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[REDACTED]")
        response_headers[key] = value

    return {
        "status_code": response.status_code,
        "duration_ms": max(0, round((time.monotonic() - started) * 1000)),
        "response_snapshot": {
            "headers": response_headers,
            "body": response_body,
            "truncated": bool(
                response.extensions.get("api_workspace_truncated", False)
            ),
        },
    }
