"""Independent HTTP client. No import from the project under test."""

import base64
from contextlib import contextmanager
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import os

HOME = Path(__file__).resolve().parent


@contextmanager
def service(args, remote):
    cmd = [
        sys.executable,
        "-EB",
        "-m",
        "roamloop_http",
        "serve",
        "--port",
        "0",
        "--mock-port",
        str(remote),
        *args,
    ]
    with subprocess.Popen(
        cmd, cwd=HOME.parent, env={"PATH": os.defpath}, stdout=subprocess.PIPE, text=True
    ) as p:
        try:
            yield json.loads(p.stdout.readline())["port"]
        finally:
            p.terminate()
            p.wait(timeout=4)


def issue(port, method, path, data=None, h=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        c.request(method, path, data, h or {})
        response = c.getresponse()
        assert response.status == 200, response.status
        return json.loads(response.read())
    finally:
        c.close()


def exercise():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, file):
            requests.append(file)
            data = (HOME / file).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            assert self.path == "/admin/api/2026-07/graphql.json"
            args = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert args["query"].strip() == (HOME / "order.graphql").read_text().strip()
            assert args["variables"]["id"] == "gid://shopify/Order/501"
            self.reply("store.json")

        def do_GET(self):
            assert self.path == "/2026-07/order/9001"
            assert self.headers["shipbob_channel_id"] == "71"
            self.reply("warehouse.json")

    raw = (HOME / "hook.json").read_bytes()
    mac = hmac.new(b"not-a-production-key-for-http-tests", raw, hashlib.sha256).digest()
    headers = {
        "X-Shopify-Shop-Domain": "fixture-green.myshopify.com",
        "X-Shopify-Topic": "orders/cancelled",
        "X-Shopify-Hmac-Sha256": base64.b64encode(mac).decode("ascii"),
        "X-Shopify-Webhook-Id": "sample-1",
        "X-Shopify-API-Version": "2026-07",
        "Content-Type": "application/json",
    }
    with (
        tempfile.TemporaryDirectory() as folder,
        ThreadingHTTPServer(("127.0.0.1", 0), Handler) as mock,
    ):
        t = threading.Thread(target=mock.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        t.start()
        try:
            args = [
                "--db",
                str(Path(folder) / "private.sqlite"),
                "--bindings",
                "examples/bindings.json",
            ]
            with service(args, mock.server_port) as port:
                state = issue(port, "POST", "/hooks/shopify", raw, headers)
                assert state["receipt"] == "queued" and requests == []
            with service(args, mock.server_port) as port:
                job = issue(port, "POST", "/_test/run", b"")
                row = issue(port, "GET", "/_test/orders/501")
                assert job["phase"] == "done" and row["result"]["cancel_clear"] is True
                assert requests == ["store.json", "warehouse.json"] * 2
                print(json.dumps(row, indent=2))
        finally:
            mock.shutdown()
            t.join(timeout=2)


if __name__ == "__main__":
    exercise()
