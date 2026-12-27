"""Versioned SQLite sessions. The MCP, OpenEnv, replay and CLI clients share this code."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from .contract import (
    POLICIES,
    VERSION,
    choice,
    code,
    dumps,
    fixture as checked_fixture,
    loads,
    prepared,
    require,
)
from .engine import apply, new_run

APP_ID = 0x524C5030


def next_step(c):
    """Public recovery hints, based solely on already observed evidence."""
    why = c["reason"]
    key = why.split(":", 1)[0]
    if key == "review_edit":
        name = why.split(":", 1)[1]
        return {"action": "review", "service": name, "edit": c["observed"][name]["edit"]}
    if c["status"] == "verified":
        return {"action": "observe", "as_of": c["verified_step"]}
    if why in ("await_intent", "await_new_intent", "denied", "new_authorization_required"):
        return {"action": "await_intent"}
    if key in (
        "cannot_stop",
        "warehouse_rejected",
        "shipment_conflict",
        "prior_stop_incomplete",
        "shipment_payment_conflict",
        "payment_identity_or_limit",
        "review_prior_refund",
        "payment_target_conflict",
        "target_below_committed",
        "review_prior_notice",
        "no_live_booking",
        "broken_booking_chain",
        "refund_reference_collision",
    ):
        return {"action": "escalate", "to": c["owner"], "reason": why}
    if c["pending"]:
        return {
            "action": "tick",
            "pending_key": c["pending"]["key"],
            "earliest": c["pending"]["due"],
            "owner": c["owner"],
        }
    return {"action": "tick", "owner": c["owner"], "reason": why}


def snapshot(name, episode, revision, actor, run):
    c = run["control"]
    return {
        "schema": VERSION,
        "session": name,
        "episode_id": episode,
        "next": next_step(c),
        "revision": revision,
        "last_client": actor,
        "clock": run["world"]["clock"],
        "step_count": run["world"]["step"],
        "done": c["status"] == "verified",
        **{
            key: c[key]
            for key in (
                "reward",
                "kind",
                "policy",
                "status",
                "reason",
                "owner",
                "goal",
                "highest",
                "verified_at",
                "verified_step",
                "pending",
                "inflight",
                "touched",
                "observed",
                "last_read",
                "approved",
                "watermarks",
                "metrics",
                "activity",
            )
        },
    }


class Session:
    """One scenario namespace. Reading state never resets a namespace or advances time."""

    def __init__(
        self,
        db: str = ":memory:",
        name: str = "demo",
        policy: str = "reconcile",
        client_id: str = "cli",
    ):
        self.name = code(name, "session")
        self.policy = choice(policy, POLICIES, "policy")
        self.client_id = code(client_id, "client id")
        self._lock = threading.RLock()
        require(
            isinstance(db, (str, Path)) and bool(str(db)) and not str(db).startswith("file:"),
            "provide a SQLite path or :memory:",
        )
        self._db = sqlite3.connect(
            str(db), check_same_thread=False, isolation_level=None, timeout=15
        )
        try:
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.execute("PRAGMA trusted_schema=OFF")
            with self._txn():
                tag = self._db.execute("PRAGMA application_id").fetchone()[0]
                if tag == 0:
                    require(
                        not self._db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone(),
                        "database is not a Reconcile sandbox",
                    )
                    self._db.execute(f"PRAGMA application_id={APP_ID}")
                    self._db.execute("PRAGMA user_version=1")
                    self._db.execute("""CREATE TABLE heads(
                        name TEXT PRIMARY KEY, episode TEXT NOT NULL, revision INTEGER NOT NULL,
                        actor TEXT NOT NULL, run TEXT NOT NULL)""")
                    self._db.execute("""CREATE TABLE journal(
                        name TEXT NOT NULL, episode TEXT NOT NULL, revision INTEGER NOT NULL,
                        actor TEXT NOT NULL, request_id TEXT, event TEXT NOT NULL, note TEXT NOT NULL,
                        PRIMARY KEY(name,revision), UNIQUE(name,request_id))""")
                else:
                    require(
                        tag == APP_ID
                        and self._db.execute("PRAGMA user_version").fetchone()[0] == 1,
                        "unsupported database",
                    )
        except BaseException:
            self.close()
            raise

    @contextmanager
    def _txn(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def _load(self):
        with self._lock:
            row = self._db.execute(
                "SELECT episode,revision,actor,run FROM heads WHERE name=?", (self.name,)
            ).fetchone()
        require(row is not None, "call reset before using this session")
        run = loads(row[3])
        require(run["control"]["policy"] == self.policy, "resume with the original policy")
        return (*row[:3], run)

    def _save(self, episode, revision, run, request_id, event, offset):
        self._db.execute(
            "INSERT OR REPLACE INTO heads VALUES(?,?,?,?,?)",
            (self.name, episode, revision, self.client_id, dumps(run)),
        )
        c = run["control"]
        note = {
            "step": run["world"]["step"],
            "clock": run["world"]["clock"],
            "activity": c["activity"],
            "effects": run["world"]["effects"][offset:],
            "status": c["status"],
            "reason": c["reason"],
        }
        self._db.execute(
            "INSERT INTO journal VALUES(?,?,?,?,?,?,?)",
            (self.name, episode, revision, self.client_id, request_id, dumps(event), dumps(note)),
        )
        return snapshot(self.name, episode, revision, self.client_id, run)

    def reset(self, fixture: str | dict = "order") -> dict:
        f = checked_fixture(fixture)
        run = new_run(f, self.policy)
        with self._txn():
            prior = self._db.execute(
                "SELECT revision FROM heads WHERE name=?", (self.name,)
            ).fetchone()
            revision = prior[0] + 1 if prior else 0
            return self._save(
                uuid.uuid4().hex, revision, run, None, {"type": "reset", "fixture": f}, 0
            )

    def step(self, action: dict) -> dict:
        meta, event = prepared(action)
        with self._txn():
            eid, rev, who, run = self._load()
            require(meta.get("episode_id", eid) == eid, "stale episode")
            rid = meta.get("request_id")
            if rid is not None:
                prior = self._db.execute(
                    "SELECT episode,event FROM journal WHERE name=? AND request_id=?",
                    (self.name, rid),
                ).fetchone()
                if prior:
                    require(
                        prior == (eid, dumps(event)), "conflicting or previous episode request id"
                    )
                    return snapshot(self.name, eid, rev, who, run)
            require(meta.get("expected_revision", rev) == rev, "stale revision")
            offset = len(run["world"]["effects"])
            apply(run, event)
            return self._save(eid, rev + 1, run, rid, event, offset)

    def state(self) -> dict:
        return snapshot(self.name, *self._load())

    def order_call(self, request: dict) -> dict:
        """Offline Order MCP read with no permission to mutate the caller's scenario."""
        from .wire import call_order

        run = self._load()[3]
        return call_order(run["config"], run["world"], request)

    def audit(self) -> dict:
        """Grader-only view. The MCP and OpenEnv tools cannot read the service truth."""
        eid, rev, actor, run = self._load()
        w = run["world"]
        return {
            "snapshot": snapshot(self.name, eid, rev, actor, run),
            "truth": w["services"],
            "effects": w["effects"],
        }

    def history(self) -> list[dict]:
        """Append-only event journal for this namespace, including the reset boundaries."""
        with self._lock:
            rows = self._db.execute(
                "SELECT episode,revision,actor,request_id,event,note FROM journal "
                "WHERE name=? ORDER BY revision",
                (self.name,),
            )
            return [
                {
                    "episode_id": eid,
                    "revision": rev,
                    "client": actor,
                    "request_id": rid,
                    "action": loads(event),
                    **loads(note),
                }
                for eid, rev, actor, rid, event, note in rows
            ]

    def close(self):
        with self._lock:
            self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
