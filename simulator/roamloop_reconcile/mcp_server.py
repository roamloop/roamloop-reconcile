"""Local MCP stdio server. Only the process owner selects the SQLite database."""

import argparse
import asyncio
import json
from contextlib import closing
from typing import Any, Literal

from mcp import MCPError, stdio_server, types
from mcp.server import Server
from pydantic import BaseModel, ValidationError

from . import __version__
from .api import Session
from .contract import POLICIES


class StateArgs(BaseModel, extra="forbid", strict=True):
    """Read the current sandbox snapshot. Use this first when resuming."""


class ResetArgs(StateArgs):
    """Replace the current episode with order, calendar or an inline fixture."""

    fixture: Literal["order", "calendar"] | dict[str, Any] = "order"


class StepArgs(StateArgs):
    """Apply one sandbox action, e.g. {"type":"tick"}. Include request_id for retries."""

    action: dict[str, Any]


class OrderArgs(StateArgs):
    """Read this fixture's originating checkout. The agent profile is a local placeholder."""

    id: str
    meta: dict[str, Any]


class Snapshot(BaseModel, extra="allow"):
    episode_id: str
    revision: int
    step_count: int
    reward: float
    done: bool
    status: str


def _error(message: str) -> types.CallToolResult:
    return types.CallToolResult(is_error=True, content=[types.TextContent(text=message)])


async def serve(session: Session, *, orders_only=False) -> None:
    tools = {
        "state": (StateArgs, session.state),
        "reset": (ResetArgs, session.reset),
        "step": (StepArgs, session.step),
    }

    if orders_only:

        def get_order(**arguments):
            request = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "get_order", "arguments": arguments},
            }
            return session.order_call(request)["result"]["structuredContent"]

        tools = {"get_order": (OrderArgs, get_order)}

    async def list_tools(ctx, params):
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=name,
                    description=model.__doc__,
                    input_schema=model.model_json_schema(),
                    output_schema=None if orders_only else Snapshot.model_json_schema(),
                    annotations=types.ToolAnnotations(
                        read_only_hint=name in ("state", "get_order"), open_world_hint=False
                    ),
                )
                for name, (model, _) in tools.items()
            ]
        )

    async def call_tool(ctx, params):
        if params.name not in tools:
            raise MCPError(code=types.INVALID_PARAMS, message="Unknown sandbox tool")
        model, operation = tools[params.name]
        try:
            args = model.model_validate(params.arguments or {})
        except ValidationError:
            return _error(f"Invalid arguments for {params.name}. See tools/list.")
        # No await within the operation. Calls on this connection run serially.
        try:
            snapshot = operation(**args.model_dump())
        except ValueError as exc:
            return _error(str(exc))
        return types.CallToolResult(
            structured_content=snapshot,
            content=[types.TextContent(text=json.dumps(snapshot, allow_nan=False))],
        )

    server = Server(
        "roamloop-order-fixture" if orders_only else "roamloop-reconcile",
        version=__version__,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=":memory:", help="Use a local file to persist episodes.")
    parser.add_argument("--name", default="demo")
    parser.add_argument("--policy", choices=POLICIES, default="reconcile")
    parser.add_argument("--client-id", default="mcp")
    parser.add_argument(
        "--orders-only", action="store_true", help="Expose only a mock get_order read."
    )
    args = vars(parser.parse_args())
    orders_only = args.pop("orders_only")
    if orders_only and args["db"] == ":memory:":
        parser.error("--orders-only requires a previously initialized --db")
    with closing(Session(**args)) as session:
        asyncio.run(serve(session, orders_only=orders_only))


if __name__ == "__main__":
    main()
