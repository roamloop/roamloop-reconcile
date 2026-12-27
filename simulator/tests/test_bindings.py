"""Optional SDK tests. The MCP clients each launch a real local stdio subprocess."""

import asyncio
import json
import sys
import unittest
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from roamloop_reconcile.api import Session

HAVE_MCP = find_spec("mcp") is not None
HAVE_OPENENV = find_spec("openenv") is not None

if HAVE_MCP:
    from mcp import Client, MCPError, StdioServerParameters

if HAVE_OPENENV:
    from roamloop_reconcile.openenv_adapter import ReconcileAction, ReconcileEnvironment
    from openenv.core.env_server import (
        Environment,
        Observation,
        State,
        deserialize_action,
        serialize_observation,
    )


def _client(db, client_id):
    return Client(
        StdioServerParameters(
            command=sys.executable,
            args=[
                "-B",
                "-m",
                "roamloop_reconcile.mcp_server",
                "--db",
                str(db),
                "--name",
                "shared",
                "--client-id",
                client_id,
                "--policy",
                "reconcile",
            ],
            cwd=Path(__file__).resolve().parents[1],
        ),
        read_timeout_seconds=20,
    )


@unittest.skipUnless(HAVE_MCP, "Install the optional mcp SDK")
class MCPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "sandbox.sqlite"

    async def call(self, client, name, **args):
        result = await client.call_tool(name, args)
        self.assertFalse(result.is_error, result.content)
        self.assertEqual(json.loads(result.content[0].text), result.structured_content)
        return result.structured_content

    async def test_discovery_and_errors_do_not_reset_or_redirect(self):
        async with _client(self.db, "reader") as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            self.assertEqual(set(tools), {"reset", "state", "step"})
            self.assertTrue(tools["state"].annotations.read_only_hint)
            for tool in tools.values():
                self.assertFalse(tool.input_schema["additionalProperties"])
                self.assertIn("episode_id", tool.output_schema["required"])
            with self.assertRaises(MCPError):
                await client.call_tool("unknown", {})
            self.assertTrue((await client.call_tool("state", {})).is_error)
            self.assertTrue(
                (await client.call_tool("step", {"action": {"type": "tick"}})).is_error
            )
            before = await self.call(client, "reset", fixture="calendar")
            other = str(self.db.with_name("other.sqlite"))
            for name, args in [
                ("reset", {"fixture": other}),
                ("reset", {"db": other}),
                ("reset", {"policy": "native"}),
                ("state", {"name": "other"}),
                ("step", {"action": {"type": "tick"}, "client_id": "other"}),
                ("step", {"action": "tick"}),
                ("step", {"action": {"type": "bogus"}}),
            ]:
                with self.subTest(name=name, args=args):
                    self.assertTrue((await client.call_tool(name, args)).is_error)
            self.assertFalse(Path(other).exists())
            self.assertEqual(await self.call(client, "state"), before)
            fresh = await self.call(client, "reset", fixture={"kind": "order", "wms_delay": 2})
            self.assertNotEqual(before["episode_id"], fresh["episode_id"])
            stale = {"action": {"type": "tick", "episode_id": before["episode_id"]}}
            self.assertTrue((await client.call_tool("step", stale)).is_error)
            self.assertEqual(await self.call(client, "state"), fresh)

    async def test_stdio_restart_and_replay(self):
        async with _client(self.db, "first") as first:
            start = await self.call(first, "reset")
            action = {
                "type": "intent",
                "op": "cancel",
                "version": 1,
                "id": "req-1",
                "request_id": "send-1",
                "expected_revision": start["revision"],
                "episode_id": start["episode_id"],
            }
            written = await self.call(first, "step", action=action)
            self.assertEqual(written["step_count"], start["step_count"] + 1)
        async with _client(self.db, "second") as second:
            resumed = await self.call(second, "state")
            self.assertEqual(resumed, written)
            self.assertEqual(await self.call(second, "step", action=action), resumed)
            after = await self.call(second, "step", action={"type": "tick"})
            self.assertEqual(after["step_count"], written["step_count"] + 1)
            self.assertEqual(after["episode_id"], start["episode_id"])

    async def test_two_processes_use_the_same_revision(self):
        async with _client(self.db, "a") as a, _client(self.db, "b") as b:
            start = await self.call(a, "reset")
            args = {"action": {"type": "tick", "expected_revision": start["revision"]}}
            results = await asyncio.gather(a.call_tool("step", args), b.call_tool("step", args))
            self.assertEqual(sum(r.is_error for r in results), 1)
            end = await self.call(a, "state")
            self.assertEqual(end, await self.call(b, "state"))
            self.assertEqual(end["step_count"], start["step_count"] + 1)

    async def test_handoff_discards_a_queued_shipment_after_cancellation(self):
        async with _client(self.db, "dispatch") as first:
            await self.call(first, "reset", fixture="order")
            ship = {"type": "intent", "id": "send", "op": "ship", "version": 1}
            await self.call(first, "step", action=ship)
            queued = await self.call(first, "step", action={"type": "prepare"})
            self.assertEqual(queued["pending"]["write"], "wms.ship")
        async with _client(self.db, "support") as second:
            self.assertEqual(await self.call(second, "state"), queued)
            cancel = {"type": "intent", "id": "stop", "op": "cancel", "version": 2}
            changed = await self.call(second, "step", action=cancel)
            self.assertEqual(changed["last_client"], "support")
            self.assertIsNone(changed["pending"])
            # Even a late commit from the old dispatch plan must leave the order unshipped.
            await self.call(second, "step", action={"type": "commit"})
            for _ in range(8):
                final = await self.call(second, "step", action={"type": "tick"})
                if final["done"]:
                    break
            self.assertTrue(final["done"])
            self.assertNotIn("truth", final)
            self.assertNotIn("effects", final)

        # Check provider effects locally, outside the agent-facing tool surface.
        with Session(db=self.db, name="shared") as grader:
            audit = grader.audit()
        self.assertNotIn("wms.shipped", [effect["effect"] for effect in audit["effects"]])
        self.assertEqual(audit["truth"]["wms"]["phase"], "cancelled")
        sent = audit["truth"]["notification"]["sent"]
        self.assertEqual([(msg["version"], msg["outcome"]) for msg in sent], [(2, "cancelled")])

    @unittest.skipUnless(HAVE_OPENENV, "Install openenv-core for cross-client testing")
    async def test_openenv_resumes_mcp_in_both_directions(self):
        async with _client(self.db, "stdio") as client:
            start = await self.call(client, "reset", fixture="calendar")
            with closing(ReconcileEnvironment(db=str(self.db), name="shared")) as env:
                self.assertEqual(env.state.snapshot, start)
                obs = env.step(ReconcileAction(payload={"type": "tick"}))
                self.assertEqual(await self.call(client, "state"), obs.snapshot)


@unittest.skipUnless(HAVE_OPENENV, "Install the optional openenv-core SDK")
class OpenEnvTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_environment_and_serialization(self):
        with closing(ReconcileEnvironment(policy="native")) as env:
            self.assertIsInstance(env, Environment)
            with self.assertRaises(ValueError):
                _ = env.state
            first = await env.reset_async(fixture="calendar", seed=3)
            self.assertIsInstance(first, Observation)
            move = {"type": "intent", "version": 1, "id": "move-1", "op": "move", "slot": "Fri"}
            planned = await env.step_async(ReconcileAction(payload=move))
            self.assertFalse(planned.done)
            action = deserialize_action({"payload": {"type": "tick"}}, ReconcileAction)
            for ticks in range(1, 9):
                obs = await env.step_async(action)
                if obs.done:
                    break
            self.assertTrue(obs.done)
            self.assertEqual(obs.reward, 1.0)
            self.assertEqual(obs.snapshot["observed"]["crm"]["a"]["slot"], "Fri")
            state = env.state
            self.assertIsInstance(state, State)
            self.assertEqual(state.episode_id, first.snapshot["episode_id"])
            self.assertEqual(state.step_count, first.snapshot["step_count"] + 1 + ticks)
            self.assertEqual(state.snapshot, obs.snapshot)
            self.assertEqual(
                serialize_observation(obs),
                {
                    "observation": {"snapshot": state.snapshot},
                    "reward": state.snapshot["reward"],
                    "done": state.snapshot["done"],
                },
            )
            with self.assertRaises(ValueError):
                env.reset(episode_id="manual")
            with self.assertRaises(ValueError):
                env.reset("calendar")
            with self.assertRaises(ValueError):
                env.step(action, timeout_s=1)
            self.assertEqual(env.state, state)
