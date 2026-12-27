"""Local stdio MCP adapter. Database path and store are set by the operator."""

import asyncio
import sqlite3
from typing import Annotated
from mcp import MCPError, stdio_server, types
from mcp.server import Server
from pydantic import BaseModel, Field, ValidationError
from . import __version__
from .contracts import MAX_ID, Fault, encode
from .views import query

Positive = Annotated[int, Field(ge=1, le=MAX_ID)]
OrderId = Positive | Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$")]


class StatusArgs(BaseModel, extra="forbid", strict=True):
    """Read one order's current queue phase, shipment states and review reasons. Pass large IDs as decimal strings."""

    order_id: OrderId


class DecisionArgs(StatusArgs):
    """Check recent cancellation evidence. False while pending, expired, unverified or on generation mismatch. Never releases goods or issues refunds."""

    expected_generation: Positive | None = None


class PageArgs(BaseModel, extra="forbid", strict=True):
    """List pending, expired or disputed cases. Follow next_after_order_id even after an empty page. The limit counts orders scanned."""

    after_order_id: OrderId | None = None
    limit: int = Field(default=25, ge=1, le=100)


SCHEMAS = {"check_cancel_clear": DecisionArgs, "order_status": StatusArgs, "list_reviews": PageArgs}


def error(code):
    return types.CallToolResult(
        is_error=True,
        content=[types.TextContent(text=encode({"error": code, "cancel_clear": False}))],
    )


async def serve(inbox):
    async def listed(ctx, params):
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=name,
                    description=model.__doc__,
                    input_schema=model.model_json_schema(),
                    annotations=types.ToolAnnotations(
                        read_only_hint=True,
                        destructive_hint=False,
                        idempotent_hint=True,
                        open_world_hint=False,
                    ),
                )
                for name, model in SCHEMAS.items()
            ]
        )

    async def called(ctx, params):
        if params.name not in SCHEMAS:
            raise MCPError(code=types.INVALID_PARAMS, message="Unknown readback tool")
        try:
            schema = SCHEMAS[params.name]
            args = schema.model_validate({} if params.arguments is None else params.arguments)
            data = query(inbox, params.name, **args.model_dump(exclude_none=True))
        except ValidationError:
            return error("invalid_arguments")
        except Fault as exc:
            return error(exc.code)
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
            return error("inbox_unavailable")
        return types.CallToolResult(
            structured_content=data, content=[types.TextContent(text=encode(data))]
        )

    server = Server(
        "roamloop-readback", version=__version__, on_list_tools=listed, on_call_tool=called
    )
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


def run(inbox):
    asyncio.run(serve(inbox))
