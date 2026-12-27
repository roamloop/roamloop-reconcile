# Local MCP and OpenEnv clients

Both adapters use the same `Session` and synthetic data. The MCP server communicates over stdin and stdout. The OpenEnv environment runs in the calling Python process. Neither starts an HTTP listener or needs a model, account, token or business service.

## Install and test

From the project root, create an isolated Python 3.11 environment. Installation downloads dependencies. The examples and tests run locally after installation.

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-sdk.txt
python -m unittest discover -s tests -p test_bindings.py -v
```

The bindings use the [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/client/) and [OpenEnv](https://pypi.org/project/openenv-core/0.3.0/). For an installed package, run `python -m pip install '.[mcp]'`, `'.[openenv]'` or `'.[mcp,openenv]'` with the desired extras. The core works without either SDK. Tests for absent bindings are skipped.

## MCP over stdio

Configure a local host to run this command from the project root with the virtual environment's Python. For a host with a different working directory, install the package with the MCP extra and use absolute paths for Python and the database.

```sh
python -m roamloop_reconcile.mcp_server --db demo.sqlite --name demo --policy reconcile --client-id local
```

The launcher chooses the SQLite file, session name, policy (`reconcile`, `native` or `native_fenced`) and client identifier. The default database is `:memory:` and disappears at process exit. Each connection serializes its calls. Only give trusted clients access to this sandbox. A client with tool access can replace the named episode.

| Tool | Arguments | Effect |
| --- | --- | --- |
| `state` | `{}` | Read the latest committed snapshot. Use this first when resuming. |
| `reset` | `{"fixture":"order"}` | Start or replace an episode. The default is `order`. Also accepts `calendar` or an inline fixture object such as `{"kind":"order","wms_delay":2}`. |
| `step` | `{"action":{"type":"tick"}}` | Apply a single action using the core's JSON format. |

Startup never calls `reset`. Uninitialized reads and steps, unexpected top-level arguments and invalid fixtures return tool errors. No tool takes a file path. Successful results contain the same JSON snapshot in text and structured form. In the Python SDK, check `result.is_error` before using `result.structured_content`.

### Restart a server and resume from another process

Run the following Python example from the project root. It creates a temporary SQLite database and exits both server processes before deleting it.

```python
import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import Client, StdioServerParameters


def connect(db, client_id):
    return Client(StdioServerParameters(
        command=sys.executable,
        args=["-m", "roamloop_reconcile.mcp_server",
              "--db", str(db), "--name", "demo", "--client-id", client_id],
    ))


async def call(client, name, **args):
    result = await client.call_tool(name, args)
    if result.is_error:
        raise RuntimeError(result.content[0].text)
    return result.structured_content


async def main():
    with TemporaryDirectory() as directory:
        db = Path(directory) / "demo.sqlite"
        async with connect(db, "one") as first:
            start = await call(first, "reset", fixture="order")
            action = {
                "type": "intent", "op": "cancel", "version": 1, "id": "req-1",
                "request_id": "send-1", "expected_revision": start["revision"],
                "episode_id": start["episode_id"],
            }
            written = await call(first, "step", action=action)

        async with connect(db, "two") as second:
            resumed = await call(second, "state")
            assert resumed["episode_id"] == written["episode_id"]
            replay = await call(second, "step", action=action)
            assert replay["revision"] == written["revision"]
            for _ in range(8):
                result = await call(second, "step", action={"type": "tick"})
                if result["done"]:
                    break
            print(result["status"], result["observed"]["wms"]["phase"])


asyncio.run(main())
```

For this fixture the output is `verified cancelled`. The cancellation request records intent. Subsequent ticks advance simulated time and check provider results.

Reuse the same file, name and policy across clients. Include `episode_id` and `expected_revision` in the action to reject a stale write. If delivery is uncertain, retry the identical action with its original `request_id`. A replay reads the current snapshot without advancing the counter. For a new decision, read `state` again and issue a fresh request ID. Request IDs must be unique across episodes within a named session.

## In-process OpenEnv

```python
from contextlib import closing
from roamloop_reconcile.openenv_adapter import ReconcileAction, ReconcileEnvironment

with closing(ReconcileEnvironment(policy="native")) as env:
    initial = env.reset(fixture="calendar")
    env.step(ReconcileAction(payload={
        "type": "intent", "version": 1, "id": "move-1", "op": "move", "slot": "Fri",
    }))
    for _ in range(8):
        obs = env.step(ReconcileAction(payload={"type": "tick"}))
        if obs.done:
            break
    print(obs.reward, obs.done, obs.snapshot["observed"]["crm"]["a"]["slot"])
    assert env.state.episode_id == initial.snapshot["episode_id"]
```

The expected output is `1.0 True Fri`. The calendar, CRM and reminder agree on Friday.

To take over an existing persistent session, construct `ReconcileEnvironment(db="demo.sqlite", name="demo", policy="reconcile")` and read `env.state` before writing. OpenEnv uses a property for state. Observations and state preserve the complete core response in `snapshot`. A true `done` means the current target has been verified. Later events or new intents can still arrive.

Fixtures are deterministic. Use the keyword `fixture` to select one. The optional nonnegative `seed` has no effect. The core assigns episode IDs. Supplying a custom `episode_id` to reset or a `timeout_s` to step raises `ValueError` before mutation.

OpenEnv loads FastMCP and Gradio on import. In a fresh process, the adapter defaults FastMCP's environment file to the null device and disables Gradio analytics and Hugging Face telemetry. Existing environment settings take precedence.

The adapter supports local Python calls and inherited `reset_async` and `step_async`. Remote OpenEnv transport and third-party host certification are outside this test scope.

## A read-only order on a second connection

Initialize the fixture once with the CLI. Keep the same file and session name when starting the buyer channel. This connection advertises only `get_order`. It cannot submit sandbox events.

```sh
python3 -m roamloop_reconcile reset --db buyer.sqlite order
python3 -m roamloop_reconcile.mcp_server --orders-only --db buyer.sqlite
```

The second command waits for a stdio MCP client. For a tool request, supply these arguments to `get_order`.

```json
{"id":"gid://shopify/Order/701","meta":{"ucp-agent":{"profile":"https://agent.invalid/ucp/profile"}}}
```

The profile is a fixed fixture value. It is never fetched. There is no credential exchange, network listener or second merchant. An out-of-scope checkout ID or request profile produces a tool error. [Protocol scope](BOUNDARIES.md) describes how the views differ.

## An end-to-end client example

Use Node.js 22+ and the Python SDK environment above. Run these commands from the source root. The optional npm install downloads a separate client library. It can be kept outside the source tree by copying the example into an existing SDK directory and running Node there with the source root as the current directory.

```sh
npm install --ignore-scripts --no-save --no-package-lock --no-audit --no-fund @modelcontextprotocol/sdk@1.32.3
node examples/handoff.mjs "$PWD/.venv/bin/python"
```

The example creates a temporary database, queues a shipment from the Python CLI, withdraws it through a TypeScript SDK client, restarts the server, finishes from the next shift and reads the order via a buyer-only connection. The final assertions count shipments, submitted refunds and message versions. The database lives only for this example.

## Control and evaluation

The interfaces above are interactive test controls. Their `step` command can inject a synthetic customer decision, failure or edit. To let a policy work under a fixed evaluator-owned schedule, use the [restricted OpenEnv worker](worker.md). To score complete traces without sharing the controller's self-assessment, use the [paired export](BLIND.md).
