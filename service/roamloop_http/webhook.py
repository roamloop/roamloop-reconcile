"""Local HTTP receiver for classic Shopify HTTPS subscriptions. No network I/O before ACK."""

from __future__ import annotations
import base64
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import sqlite3
import time
from .contracts import SHOPIFY_VERSION, TOPICS, Fault, encode, gid, instant, need, number, strict
from .journal import digest
from .provider import Reader

FIXTURE_SIGNING = b"not-a-production-key-for-http-tests"
MAX_BYTES = 1_048_576


def one(headers, key, *, optional=False):
    items = headers.get_all(key, [])
    if optional and not items:
        return None
    need(
        len(items) == 1 and not any(ord(c) < 32 or ord(c) > 126 for c in items[0]), "invalid_header"
    )
    return items[0]


def body_length(headers):
    need(
        not headers.get_all("Transfer-Encoding", [])
        and not headers.get_all("Content-Encoding", []),
        "unsupported_encoding",
    )
    size = one(headers, "Content-Length")
    need(re.fullmatch(r"[0-9]{1,10}", size), "bad_length")
    size = int(size)
    need(0 < size <= MAX_BYTES, "bad_length")
    need(
        one(headers, "Content-Type").split(";", 1)[0].strip().lower() == "application/json",
        "json_only",
    )
    return size


def failure_status(exc):
    return dict(
        signature=401,
        store_mismatch=403,
        delivery_conflict=409,
        unmapped=404,
        bad_length=413,
        json_only=415,
    ).get(exc.code, 400)


def ingest(inbox, secret, headers, raw):
    # Shopify signs the exact bytes. The shop label and topic are routing hints, not signatures.
    supplied = one(headers, "X-Shopify-Hmac-Sha256")
    expected = base64.b64encode(hmac.digest(secret, raw, "sha256")).decode("ascii")
    need(hmac.compare_digest(supplied, expected), "signature")
    need(one(headers, "X-Shopify-Shop-Domain") == inbox.shop, "store_mismatch")
    topic = one(headers, "X-Shopify-Topic")
    need(topic in TOPICS, "topic")
    version = one(headers, "X-Shopify-API-Version", optional=True)
    need(version in (None, SHOPIFY_VERSION), "api_version_changed")
    delivery = one(headers, "X-Shopify-Webhook-Id")
    need(re.fullmatch(r"[!-~]{1,256}", delivery) and "," not in delivery, "bad_delivery")
    data = strict(raw)
    order = number(data.get("id"))
    if "admin_graphql_api_id" in data:
        need(data["admin_graphql_api_id"] == gid("Order", order), "order_identity")
    at = instant(data.get("updated_at"))
    cancelled = data.get("cancelled_at") is not None
    if cancelled:
        need(instant(data["cancelled_at"]) <= at, "invalid_cancellation_time")
    if topic == "orders/cancelled":
        need(cancelled, "missing_cancellation_time")
    return inbox.enqueue(
        order, trigger=at, cancelled=cancelled, delivery=delivery, body_hash=digest(raw)
    )


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # No handler traceback may include a request, headers or fixture credentials.
        pass


def serve(inbox, secret, *, port=0, mock_port=None, listen="127.0.0.1"):
    need(
        listen in ("127.0.0.1", "0.0.0.0") and not (inbox.fixture and listen != "127.0.0.1"),
        "listener_scope",
    )
    need(type(port) is int and 0 <= port < 65536, "bad_port")
    need(isinstance(secret, bytes) and len(secret) > 0, "missing_signing_key")
    need(
        inbox.fixture == (mock_port is not None) and inbox.fixture == (secret == FIXTURE_SIGNING),
        "mode_mismatch",
    )

    def mock_reader(link):
        return Reader(link.shop, link.channel, "fixture-shop", "fixture-wms", local_port=mock_port)

    if inbox.fixture:
        mock_reader(next(iter(inbox.links.values())))

    class Handler(BaseHTTPRequestHandler):
        server_version = "Readback"
        sys_version = ""

        def setup(self):
            self.request.settimeout(2.5)
            super().setup()

        def log_message(self, *args):
            pass

        def answer(self, code, value):
            out = encode(value).encode()
            self.close_connection = True
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(out)

        def read_blob(self):
            size = body_length(self.headers)
            end = time.monotonic() + 2.0
            body = bytearray()
            while len(body) < size:
                left = end - time.monotonic()
                if left <= 0:
                    raise TimeoutError()
                self.request.settimeout(left)
                chunk = self.rfile.read1(min(size - len(body), 65536))
                need(chunk, "short_body")
                body.extend(chunk)
            return bytes(body)

        def handle_local(self):
            if self.command == "GET" and self.path == "/healthz":
                return 200, {"ok": True}
            if self.command == "POST" and self.path == "/hooks/shopify":
                status = ingest(inbox, secret, self.headers, self.read_blob())
                return 200, dict(receipt=status)
            if inbox.fixture and self.client_address[0] == "127.0.0.1":
                if self.command == "POST" and self.path == "/_test/run":
                    return 200, inbox.once(mock_reader)
                ident = re.fullmatch(r"/_test/orders/([1-9][0-9]{0,18})", self.path)
                if self.command == "GET" and ident:
                    return 200, inbox.show(int(ident[1]))
            return 404, dict(error="not_found")

        def go(self):
            try:
                status, payload = self.handle_local()
            except Fault as exc:
                status = failure_status(exc)
                payload = {"error": exc.code}
            except (sqlite3.Error, OSError):
                status, payload = 503, dict(error="storage_or_timeout")
            except Exception:
                status, payload = 500, dict(error="internal")
            self.answer(status, payload)

        do_GET = go
        do_POST = go

    return QuietServer((listen, port), Handler)
