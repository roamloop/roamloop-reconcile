"""ASGI ingress. Only the receipt and liveness routes exist on this surface."""

import asyncio
from email.message import Message
import sqlite3

from .contracts import Fault, encode, need
from .webhook import FIXTURE_SIGNING, body_length, failure_status, ingest


def application(inbox, secret):
    need(not inbox.fixture and secret and secret != FIXTURE_SIGNING, "mode_mismatch")

    async def dispatch(scope, receive):
        path = scope.get("raw_path", scope["path"].encode())
        if scope.get("query_string"):
            return 404, {"error": "not_found"}
        if scope["method"] == "GET" and path == b"/healthz":
            return 200, {"ok": True}
        if scope["method"] != "POST" or path != b"/hooks/shopify":
            return 404, {"error": "not_found"}
        headers = Message()
        for key, value in scope["headers"]:
            headers[key.decode("ascii")] = value.decode("latin-1")
        size = body_length(headers)
        buf = bytearray()
        async with asyncio.timeout(2):
            while True:
                msg = await receive()
                need(msg["type"] == "http.request", "short_body")
                piece = msg.get("body", b"")
                need(len(piece) + len(buf) <= size, "bad_length")
                buf.extend(piece)
                if not msg.get("more_body", False):
                    break
        need(len(buf) == size, "short_body")
        receipt = await asyncio.to_thread(ingest, inbox, secret, headers, bytes(buf))
        return 200, {"receipt": receipt}

    async def app(scope, receive, send):
        try:
            status, data = await dispatch(scope, receive)
        except Fault as exc:
            status, data = failure_status(exc), {"error": exc.code}
        except (ValueError, UnicodeError):
            status, data = 400, {"error": "invalid_header"}
        except (sqlite3.Error, OSError):
            status, data = 503, {"error": "storage_or_timeout"}
        except Exception:
            status, data = 500, {"error": "internal"}
        body = encode(data).encode("ascii")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"cache-control", b"no-store"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    return app


def run(inbox, secret, host, port):
    import uvicorn

    need(0 < port < 65536, "bad_port")
    uvicorn.run(
        application(inbox, secret),
        host=host,
        port=port,
        loop="asyncio",
        interface="asgi3",
        http="h11",
        ws="none",
        lifespan="off",
        log_config=None,
        access_log=False,
        server_header=False,
        proxy_headers=False,
        limit_concurrency=64,
        workers=1,
        timeout_keep_alive=5,
        timeout_graceful_shutdown=10,
    )
