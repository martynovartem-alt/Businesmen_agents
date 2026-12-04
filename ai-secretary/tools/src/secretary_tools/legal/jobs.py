"""Legal jobs: started by a tool call, finished in the background.

Hermes cuts any tool call after seven minutes, and a new message from the owner interrupts a
running one (checked on the VM on 4 December 2026). So a job never depends on the call that
started it: it runs in a thread of the tool server, its result is kept here, and any later call
can pick it up.

More than one process may look at the same jobs: the tool server, a second copy of it that a
scheduled run started, an operator command. So nothing here trusts memory:
  - a running job writes the time every ten seconds; a job silent for ninety seconds has lost
    its process and is marked failed by whoever looks at it next;
  - "ready -> running" is one database statement, so a job cannot be started twice.

The request and the finished answer are stored in legal.db on the VM, for `keep_days` days.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from typing import Callable

from ..config import ClientConfig
from .llm import LLMError

log = logging.getLogger(__name__)
FIELDS = ("status", "request", "answers", "rounds", "brief", "text", "error", "usage", "beat", "delivered", "context")
BEAT_SECONDS = 10           # a running job writes the time this often
STALE_SECONDS = 90          # a running job silent for this long has lost its process
INTERRUPTED = "the job was cut off by a restart"


class Jobs:
    def __init__(self, cfg: ClientConfig, clock: Callable[[], float] = time.time):
        self.cfg = cfg
        self._clock = clock
        self._db_path = cfg.data_dir / "legal.db"
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, status TEXT NOT NULL,
                request TEXT NOT NULL DEFAULT '', answers TEXT NOT NULL DEFAULT '', rounds INTEGER NOT NULL DEFAULT 0,
                brief TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
                usage TEXT NOT NULL DEFAULT '', beat REAL NOT NULL DEFAULT 0, delivered INTEGER NOT NULL DEFAULT 0)""")
            have = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
            if "context" not in have:           # added after the first install: what a follow-up question refers to
                db.execute("ALTER TABLE jobs ADD COLUMN context TEXT NOT NULL DEFAULT ''")
            db.execute("DELETE FROM jobs WHERE created_at < date(?, ?)",
                       (cfg.today().isoformat(), f"-{int(cfg.legal.keep_days)} days"))

    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._db_path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    def _now(self) -> str:
        return self.cfg.now().isoformat(timespec="seconds")

    @staticmethod
    def _key(job_id: str) -> str:
        return (job_id or "").strip().upper()

    def new(self, request: str) -> str:
        db = self._db()
        try:
            db.execute("BEGIN IMMEDIATE")           # two processes must not hand out the same number
            last = db.execute("SELECT COALESCE(MAX(CAST(SUBSTR(id, 3) AS INTEGER)), 0) FROM jobs").fetchone()[0]
            job_id = f"L-{last + 1:04d}"
            db.execute("INSERT INTO jobs(id, created_at, updated_at, status, request) VALUES (?,?,?,?,?)",
                       (job_id, self._now(), self._now(), "asking", request))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        finally:
            db.close()
        return job_id

    def get(self, job_id: str) -> dict | None:
        key = self._key(job_id)
        with self._db() as db:
            db.execute("UPDATE jobs SET status='failed', error=?, updated_at=? "
                       "WHERE id=? AND status='running' AND beat < ?",
                       (INTERRUPTED, self._now(), key, self._clock() - STALE_SECONDS))
            row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
        return dict(row) if row else None

    def save(self, job_id: str, **fields) -> None:
        assert set(fields) <= set(FIELDS), fields
        sets = ", ".join(f"{k}=?" for k in fields)
        with self._db() as db:
            db.execute(f"UPDATE jobs SET {sets}, updated_at=? WHERE id=?",
                       (*fields.values(), self._now(), self._key(job_id)))

    def start(self, job_id: str, run: Callable[[str, str], dict]) -> bool:
        """Start the job in the background if it is ready. False when it is already running or finished."""
        key = self._key(job_id)
        with self._db() as db:
            taken = db.execute("UPDATE jobs SET status='running', beat=?, updated_at=? WHERE id=? AND status='ready'",
                               (self._clock(), self._now(), key)).rowcount
            if taken != 1:
                return False
            brief = db.execute("SELECT brief FROM jobs WHERE id=?", (key,)).fetchone()[0]
        threading.Thread(target=self._work, args=(key, brief, run), daemon=True, name=f"legal-{key}").start()
        return True

    def _work(self, job_id: str, brief: str, run: Callable[[str, str], dict]) -> None:
        done = threading.Event()

        def beat() -> None:
            while not done.wait(BEAT_SECONDS):
                with self._db() as db:
                    db.execute("UPDATE jobs SET beat=? WHERE id=? AND status='running'", (self._clock(), job_id))
        threading.Thread(target=beat, daemon=True, name=f"legal-beat-{job_id}").start()
        try:
            out = run(job_id, brief)
            usage = json.dumps(out.get("usage") or {})
            if out.get("ask"):              # the writer needs a fact from the owner: back to questions
                self.save(job_id, status="asking", text=out["ask"], usage=usage)
            else:
                self.save(job_id, status="done", text=out["text"], usage=usage)
        except LLMError as e:
            self.save(job_id, status="failed", error=str(e))
        except Exception as e:              # a bug must end as a failed job with a reason, never as silence
            log.warning("legal job %s crashed: %s", job_id, type(e).__name__)
            self.save(job_id, status="failed", error=f"internal error ({type(e).__name__})")
        finally:
            done.set()

    def wait(self, job_id: str, seconds: float, poll: float = 2.0,
             sleep: Callable[[float], None] = time.sleep) -> dict | None:
        """The job as it stands when it stops (done, failed or back to questions), or after `seconds`."""
        deadline = time.monotonic() + seconds
        while True:
            job = self.get(job_id)
            if job is None or job["status"] not in ("ready", "running") or time.monotonic() >= deadline:
                return job
            sleep(poll)

    def recent(self, days: int = 30) -> list[dict]:
        """Jobs of the last days for the operator: numbers only, never the question or the answer."""
        with self._db() as db:
            rows = db.execute("SELECT id, created_at, updated_at, status, rounds, usage, error, delivered FROM jobs "
                              "WHERE created_at >= date(?, ?) ORDER BY id",
                              (self.cfg.today().isoformat(), f"-{int(days)} days")).fetchall()
        out = []
        for r in rows:
            row = dict(r)
            try:
                row["usage"] = json.loads(row["usage"] or "{}")
            except ValueError:
                row["usage"] = {}
            out.append(row)
        return out
