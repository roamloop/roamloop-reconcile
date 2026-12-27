"""The mock service needs no credentials. Network reads require a separate explicit invocation."""

from __future__ import annotations
import argparse
import os
from pathlib import Path
import sqlite3
import sys
import time
from .contracts import Fault, encode, need, parse_bindings, number
from .journal import Inbox
from .provider import Reader
from .webhook import FIXTURE_SIGNING, serve


def parse(argv):
    cli = argparse.ArgumentParser(
        prog="roamloop-http", description="Inspect shipment-level readback for one store."
    )
    commands = cli.add_subparsers(dest="command", required=True)
    show = commands.add_parser("demo", help="two fresh HTTP receivers and a local provider fixture")
    show.add_argument(
        "--case",
        choices=["clear", "split", "late", "swap", "replace", "hidden", "hold"],
        default="split",
    )
    for name in ("serve", "work", "show", "recheck", "mcp"):
        p = commands.add_parser(name)
        p.add_argument(
            "--bindings", required=True, type=Path, help="approved one-store allocation file"
        )
        p.add_argument("--db", required=True, type=Path, help="dedicated private SQLite file")
        if name == "serve":
            p.add_argument(
                "--asgi",
                action="store_true",
                help="use the optional Uvicorn ingress with a fixed port, receive-only",
            )
            p.add_argument(
                "--listen",
                choices=("127.0.0.1", "0.0.0.0"),
                default="127.0.0.1",
                help="only use 0.0.0.0 on a private container network behind an ingress",
            )
            p.add_argument("--port", type=int, default=8765, help="0 selects a free port")
            p.add_argument(
                "--mock-port",
                type=int,
                help="test only, numeric loopback providers with fixture credentials",
            )
        elif name == "work":
            p.add_argument(
                "--loop",
                action="store_true",
                help="keep checking for due work, emitting one record per handled job",
            )
            p.add_argument(
                "--idle-seconds", type=int, choices=range(1, 61), metavar="1..60", default=2
            )
            p.add_argument(
                "--live-read",
                action="store_true",
                required=True,
                help="one job, only the configured provider hosts",
            )
            p.add_argument(
                "--channel",
                type=int,
                required=True,
                help="ShipBob sales channel authorized by the operator",
            )
            p.add_argument(
                "--shop", required=True, help="expected canonical myshopify.com hostname"
            )
        else:
            if name != "mcp":
                p.add_argument("--order", type=int, required=True)
            p.add_argument("--fixture", action="store_true", help="read a test inbox")
    return cli.parse_args(argv)


def emit(data):
    print(encode(data), flush=True)


def main(argv=None):
    args = parse(argv)
    try:
        if args.command == "demo":
            from .demo import demo

            d = demo(args.case)
            emit(d)
            return 0
        shop, links = parse_bindings(args.bindings.read_bytes())
        fixture = getattr(args, "fixture", False) or getattr(args, "mock_port", None) is not None
        if args.command == "work":
            need(
                args.shop == shop
                and all(x.channel == number(args.channel) for x in links.values()),
                "wrong_binding",
            )
            reader = Reader(
                shop,
                args.channel,
                os.environ.get("SHOPIFY_ACCESS_TOKEN", ""),
                os.environ.get("SHIPBOB_TOKEN", ""),
            )
        if args.command != "serve":
            need(args.db.is_file(), "unknown_inbox")
        inbox = Inbox(
            args.db, shop, links, fixture=fixture, readonly=args.command in ("mcp", "show")
        )
        if args.command == "mcp":
            try:
                from .mcp_server import run
            except ImportError:
                raise Fault("install_mcp_extra") from None
            run(inbox)
            return 0
        if args.command == "serve":
            key = (
                FIXTURE_SIGNING
                if fixture
                else os.environ.get("SHOPIFY_WEBHOOK_SECRET", "").encode()
            )
            if args.asgi:
                need(not fixture, "mode_mismatch")
                need(key, "missing_signing_key")
                from .ingress import run as run_ingress

                try:
                    run_ingress(inbox, key, args.listen, args.port)
                except ImportError:
                    raise Fault("install_ingress_extra") from None
                return 0
            need(args.listen == "127.0.0.1", "use_asgi_for_private_ingress")
            with serve(
                inbox, key, port=args.port, mock_port=args.mock_port, listen=args.listen
            ) as server:
                emit(
                    dict(
                        address=args.listen,
                        port=server.server_port,
                        mode="fixture" if fixture else "receive_only",
                    )
                )
                server.serve_forever()
        if args.command == "work":
            while True:
                outcome = inbox.once(lambda _: reader)
                if outcome["phase"] != "idle" or not args.loop:
                    if args.loop:
                        outcome.pop("order", None)
                    emit(outcome)
                if not args.loop:
                    break
                if outcome["phase"] == "idle":
                    time.sleep(args.idle_seconds)
        if args.command == "show":
            emit(inbox.show(args.order))
        if args.command == "recheck":
            need(args.order in links, "unmapped")
            emit(dict(receipt=inbox.enqueue(args.order)))
        return 0
    except KeyboardInterrupt:
        return 130
    except (OSError, sqlite3.Error, Fault) as exc:
        print(
            encode(dict(error=exc.code if isinstance(exc, Fault) else "storage_or_listener")),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
