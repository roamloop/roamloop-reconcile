"""A small durable inbox. ACK after commit, never during a provider round trip."""

from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import time
from .contracts import Fault, encode, instant, need, number, shop_label
from .evidence import observe

DDL = (
    "CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY CHECK(id=1), manifest TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS receipts (
 delivery TEXT PRIMARY KEY, digest TEXT NOT NULL, first_seen REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS jobs (
 id INTEGER PRIMARY KEY, generation INTEGER NOT NULL, trigger TEXT, cancelled INTEGER NOT NULL,
 attempt INTEGER NOT NULL, phase TEXT NOT NULL, due REAL NOT NULL, ticket TEXT, expires REAL,
 memory TEXT NOT NULL, result TEXT)""",
    """CREATE TABLE IF NOT EXISTS log (
 row_id INTEGER PRIMARY KEY, id INTEGER NOT NULL, generation INTEGER NOT NULL, attempt INTEGER NOT NULL,
 finished REAL NOT NULL, phase TEXT NOT NULL, outcome TEXT NOT NULL, reasons TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS jobs_due ON jobs(phase,due)",
)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class Claim:
    order: int
    generation: int
    trigger: str | None
    cancelled: bool
    attempt: int
    ticket: str
    memory: dict
    started: float


class Inbox:
    def __init__(
        self,
        path,
        shop,
        links,
        *,
        fixture=False,
        clock=time.time,
        lease=180,
        max_attempts=3,
        readonly=False,
    ):
        self.shop = shop_label(shop)
        need(
            links and all(i == link.order and link.shop == shop for i, link in links.items()),
            "wrong_binding",
        )
        self.links = dict(links)
        self.fixture = fixture
        self.clock = clock
        self.lease = number(lease)
        self.max_attempts = number(max_attempts)
        self.readonly = readonly
        self.path = Path(path).absolute()
        flags = os.O_RDONLY if readonly else os.O_RDWR | os.O_CREAT
        fd = os.open(self.path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            st = os.fstat(fd)
            need(
                stat.S_ISREG(st.st_mode) and not (st.st_mode & 0o077) and st.st_nlink == 1,
                "private_db_required",
            )
        finally:
            os.close(fd)
        self.manifest = digest(
            encode([2, shop, fixture, sorted(v.signature for v in links.values())]).encode()
        )
        if readonly:
            with self.db():
                return
        with self.db(True, init=True) as db:
            for sql in DDL:
                db.execute(sql)
            db.execute("INSERT OR IGNORE INTO config VALUES(1,?)", (self.manifest,))
            self._bound(db)

    def _bound(self, db):
        row = db.execute("SELECT manifest FROM config WHERE id=1").fetchone()
        need(row and row["manifest"] == self.manifest, "db_scope_changed")

    @contextmanager
    def db(self, write=False, *, init=False):
        need(not self.readonly or not write, "read_only")
        target = self.path.as_uri() + ("?mode=ro" if self.readonly else "?mode=rw")
        conn = sqlite3.connect(target, uri=True, timeout=0.45, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            if self.readonly:
                conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if not init:
                self._bound(conn)
            yield conn
            conn.commit()
        finally:
            conn.close()

    def enqueue(self, order, *, trigger=None, cancelled=False, delivery=None, body_hash=None):
        number(order)
        if trigger:
            trigger = instant(trigger)
        with self.db(True) as db:
            now = self.clock()
            if delivery is not None:
                key = digest(delivery.encode("ascii"))
                old = db.execute("SELECT digest FROM receipts WHERE delivery=?", (key,)).fetchone()
                if old:
                    need(old["digest"] == body_hash, "delivery_conflict")
                    return "duplicate"
                db.execute("INSERT INTO receipts VALUES(?,?,?)", (key, body_hash, now))
            if order not in self.links:
                return "unmapped"
            db.execute(
                """INSERT INTO jobs(id,generation,trigger,cancelled,attempt,phase,due,memory)
                      VALUES(?,1,?,?,0,'waiting',?,'{}')
                      ON CONFLICT(id) DO UPDATE SET
                      generation=generation+1, trigger=CASE WHEN trigger IS NULL OR excluded.trigger>trigger
                      THEN excluded.trigger ELSE trigger END, cancelled=max(cancelled,excluded.cancelled),
                      attempt=0,phase='waiting',due=excluded.due,result=NULL""",
                (order, trigger, int(cancelled), now),
            )
            return "queued"

    def claim(self):
        with self.db(True) as db:
            now = self.clock()
            job = db.execute(
                """SELECT * FROM jobs WHERE phase IN ('waiting','checking','retry') AND due<=?
                   AND (ticket IS NULL OR expires<=?) ORDER BY due,id LIMIT 1""",
                (now, now),
            ).fetchone()
            if not job:
                return None
            ticket = secrets.token_hex(16)
            memory = json.loads(job["memory"])
            if job["ticket"] is not None:
                # A worker died, stalled, or lost the lease mid-read. We cannot
                # reconstruct the last bytes it saw before its next commit.
                memory["interrupted_read"] = True
            db.execute(
                "UPDATE jobs SET phase='checking',ticket=?,expires=?,attempt=attempt+1,memory=?,result=NULL WHERE id=?",
                (ticket, now + self.lease, encode(memory), job["id"]),
            )
            return Claim(
                job["id"],
                job["generation"],
                job["trigger"],
                bool(job["cancelled"]),
                job["attempt"] + 1,
                ticket,
                memory,
                now,
            )

    def checkpoint(self, claim):
        with self.db(True) as db:
            now = self.clock()
            changed = db.execute(
                """UPDATE jobs SET memory=? WHERE id=? AND ticket=? AND expires>?""",
                (encode(claim.memory), claim.order, claim.ticket, now),
            )
            need(changed.rowcount == 1, "lease_lost")

    def finish(self, claim, result, memory, *, retry=False, delay=0):
        with self.db(True) as db:
            now = self.clock()
            current = db.execute("SELECT * FROM jobs WHERE id=?", (claim.order,)).fetchone()
            if not current or current["ticket"] != claim.ticket or now >= current["expires"]:
                return "lease_lost"
            need(now >= claim.started, "clock_moved_backwards")
            result = dict(result, started_at=claim.started, checked_at=now)
            if current["generation"] != claim.generation:
                # A new event arrived during the read. Keep risks, discard the obsolete verdict.
                db.execute(
                    "UPDATE jobs SET ticket=NULL,expires=NULL,memory=? WHERE id=?",
                    (encode(memory), claim.order),
                )
                phase = "superseded"
            else:
                phase = "retry" if retry and claim.attempt < self.max_attempts else "done"
                due = now + max(delay, 2 ** min(10, claim.attempt)) if phase == "retry" else now
                db.execute(
                    """UPDATE jobs SET phase=?,ticket=NULL,expires=NULL,memory=?,result=?,due=? WHERE id=?""",
                    (phase, encode(memory), encode(result), due, claim.order),
                )
            db.execute(
                "INSERT INTO log(id,generation,attempt,finished,phase,outcome,reasons) VALUES(?,?,?,?,?,?,?)",
                (
                    claim.order,
                    claim.generation,
                    claim.attempt,
                    now,
                    phase,
                    result["outcome"],
                    encode(result["reasons"]),
                ),
            )
            return phase

    def once(self, get_reader):
        job = self.claim()
        if not job:
            return {"phase": "idle"}
        link = self.links[job.order]
        delay = 0
        try:
            reader = get_reader(link)
            result, memory, retry = observe(
                reader,
                link,
                trigger=job.trigger,
                cancel_hint=job.cancelled,
                previous=job.memory,
                checkpoint=lambda: self.checkpoint(job),
            )
        except Fault as exc:
            result = dict(
                outcome="review", cancel_clear=False, reasons=[exc.code], binding=link.signature
            )
            memory = job.memory
            retry = exc.retry
            delay = exc.delay
        phase = self.finish(job, result, memory, retry=retry, delay=delay)
        return {
            "order": job.order,
            "generation": job.generation,
            "phase": phase,
            "attempt": job.attempt,
        }

    def show(self, order):
        number(order)
        need(order in self.links, "unmapped")
        with self.db() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (order,)).fetchone()
            return self._present(order, row)

    def _present(self, order, row):
        if row is None:
            return dict(order=order, phase="absent", result=None)
        res = dict(
            order=order,
            phase=row["phase"],
            generation=row["generation"],
            attempt=row["attempt"],
            trigger=row["trigger"],
            result=json.loads(row["result"]) if row["result"] else None,
        )
        # This is durable adverse history across generations. Never reconstruct a
        # previous verdict or inject it into the current result.
        memory = json.loads(row["memory"])
        res["historical_completed"] = memory.get("completed", [])
        if row["phase"] == "retry":
            res["retry_at"] = row["due"]
        result = res["result"]
        if result:
            now = self.clock()
            start = result["started_at"]
            end = result["checked_at"]
            stale = not (start <= end <= now < start + 300)
            if stale:
                result.update(
                    cancel_clear=False,
                    outcome="review",
                    reasons=sorted({*result["reasons"], "expired_observation"}),
                )
            if row["phase"] != "done":
                result["cancel_clear"] = False
        return res

    def page(self, after_order_id, limit):
        number(after_order_id, zero=True)
        need(number(limit) <= 100, "page_size")
        with self.db() as db:
            rows = db.execute(
                "SELECT * FROM jobs WHERE id>? ORDER BY id LIMIT ?", (after_order_id, limit + 1)
            ).fetchall()
            need(all(row["id"] in self.links for row in rows), "unmapped")
            return [self._present(row["id"], row) for row in rows[:limit]], (
                rows[limit - 1]["id"] if len(rows) > limit else None
            )
