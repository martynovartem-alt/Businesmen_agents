"""Task store: Google Sheet as the client-visible store, SQLite as local copy and outbox.

Capture is local-first. A new task is written to SQLite and to the outbox in one
transaction before anything touches the network, so a Google outage, a hung
request or a killed process cannot lose it. The outbox is flushed to the sheet
right after, and again at the start of every later call.

Write path: local change + outbox entry (one transaction) -> flush: one fresh
read of the sheet to find rows by ID, then the writes.
Read path: flush the outbox, then pull the Задачи tab so edits the owner made by hand
are picked up. If Google is unreachable the local copy is used and the result
says so (`sheet_status`). A failed call costs one network timeout, not one per task.

ID safety: before a queued row overwrites a sheet row with the same ID, the two
creation times are compared. If they differ, the sheet already holds a different
task under that ID (the local store was reset or restored), and the local task
is renumbered and appended instead of overwriting.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from ..config import ClientConfig
from ..sheets import IDEAS_TAB, TASKS_TAB, Workbook, parse_date, parse_datetime, text
from .dates import month_day, resolve_day
from .model import CLOSED_STATUSES, OPEN_STATUSES, STATUSES, Task

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY, created TEXT, text TEXT, status TEXT, due_date TEXT, due_time TEXT,
  person TEXT, first_due TEXT, moves INTEGER, closed TEXT, source TEXT, corrected INTEGER,
  source_message TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, ts TEXT, kind TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS outbox (
  task_id TEXT PRIMARY KEY, queued_at TEXT, attempts INTEGER DEFAULT 0, last_error TEXT
);
CREATE TABLE IF NOT EXISTS sent_lists (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, day TEXT, ts TEXT, items TEXT
);
CREATE TABLE IF NOT EXISTS ideas (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, idea TEXT, findings TEXT, next_steps TEXT,
  sheet_written INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS notes (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, text TEXT, topic TEXT
);
CREATE TABLE IF NOT EXISTS repeats (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT, text TEXT, person TEXT, due_time TEXT,
  every TEXT, day INTEGER, next TEXT, active INTEGER DEFAULT 1
);
"""
REPEAT_AHEAD_DAYS = 35      # a repeating task exists as an ordinary task this far ahead, so «что на 23-е» shows it

_SAME_TASK_TOLERANCE = timedelta(seconds=90)


class TaskError(ValueError):
    pass


def _id_number(task_id: Any) -> int:
    try:
        return int(str(task_id).split("-")[1])
    except (IndexError, ValueError):
        return 0


class TaskStore:
    def __init__(self, cfg: ClientConfig, workbook: Workbook | None, db_path: Path | None = None):
        self.cfg = cfg
        self.wb = workbook
        self.db_path = db_path or cfg.data_dir / "tasks.db"
        # autocommit mode; write transactions are explicit (BEGIN IMMEDIATE) so that ID
        # allocation is atomic even if two server processes share the file
        self._db = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self.sheet_status = "local-only" if workbook is None else "ok"
        self._layout_ready = False
        self._renumbered: dict[str, str] = {}

    # ------------------------------------------------------------------ helpers
    def _now(self) -> datetime:
        return self.cfg.now().replace(tzinfo=None, second=0, microsecond=0)

    def _today(self) -> date:
        return self.cfg.today()

    @contextmanager
    def _tx(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield self._db
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise

    @staticmethod
    def _row_to_task(r: sqlite3.Row) -> Task:
        return Task(
            id=r["id"], created=parse_datetime(r["created"]) or datetime.min, text=r["text"],
            status=r["status"], due_date=parse_date(r["due_date"]), due_time=r["due_time"],
            person=r["person"], first_due=parse_date(r["first_due"]), moves=r["moves"] or 0,
            closed=parse_date(r["closed"]), source=r["source"] or "text",
            corrected=bool(r["corrected"]), source_message=r["source_message"] or "",
            updated_at=parse_datetime(r["updated_at"]),
        )

    def _save_local(self, t: Task) -> None:
        def iso(v):
            return v.isoformat() if v else None
        self._db.execute(
            """INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET created=excluded.created, text=excluded.text,
               status=excluded.status, due_date=excluded.due_date, due_time=excluded.due_time,
               person=excluded.person, first_due=excluded.first_due, moves=excluded.moves,
               closed=excluded.closed, source=excluded.source, corrected=excluded.corrected,
               source_message=COALESCE(NULLIF(excluded.source_message,''), tasks.source_message),
               updated_at=excluded.updated_at""",
            (t.id, t.created.strftime("%Y-%m-%d %H:%M"), t.text, t.status, iso(t.due_date),
             t.due_time, t.person, iso(t.first_due), t.moves, iso(t.closed), t.source,
             int(t.corrected), t.source_message, (t.updated_at or self._now()).strftime("%Y-%m-%d %H:%M")),
        )

    def _event(self, task_id: str, kind: str, **detail: Any) -> None:
        self._db.execute("INSERT INTO events(task_id, ts, kind, detail) VALUES (?,?,?,?)",
                         (task_id, self._now().strftime("%Y-%m-%d %H:%M"), kind,
                          json.dumps(detail, ensure_ascii=False, default=str)))

    def _get_local(self, task_id: str) -> Task:
        r = self._db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if r is None:
            raise TaskError(f"no task with id {task_id}")
        return self._row_to_task(r)

    def all_local(self) -> list[Task]:
        return [self._row_to_task(r) for r in self._db.execute("SELECT * FROM tasks ORDER BY id")]

    def _next_id(self, also_taken: Iterable[str] = ()) -> str:
        n = max([_id_number(tid) for (tid,) in self._db.execute("SELECT id FROM tasks")]
                + [_id_number(t) for t in also_taken] + [0])
        return f"T-{n + 1:04d}"

    # ------------------------------------------------------------------ sheet sync
    def _ensure_layout(self) -> None:
        if self.wb is not None and not self._layout_ready:
            self.wb.ensure_layout()
            self._layout_ready = True

    def _enqueue(self, task_ids: Iterable[str]) -> None:
        """Queue rows for the sheet. Call inside the transaction that changed them."""
        for tid in task_ids:
            self._db.execute("INSERT OR IGNORE INTO outbox(task_id, queued_at, attempts) VALUES (?,?,0)",
                             (tid, self._now().isoformat()))

    def _push_failed(self, error: Exception) -> None:
        log.warning("sheet write failed, rows stay queued: %s", error)
        self.sheet_status = "unreachable"
        self._db.execute("UPDATE outbox SET attempts = attempts + 1, last_error = ?", (str(error)[:300],))

    def _renumber(self, t: Task, taken: Iterable[str]) -> Task:
        """Give a not-yet-pushed local task a fresh ID because the sheet uses its ID for another task."""
        old = t.id
        with self._tx():
            new = self._next_id(taken)
            self._db.execute("UPDATE tasks SET id=? WHERE id=?", (new, old))
            self._db.execute("UPDATE events SET task_id=? WHERE task_id=?", (new, old))
            self._db.execute("UPDATE outbox SET task_id=? WHERE task_id=?", (new, old))
            self._event(new, "renumbered", frm=old)
        log.warning("task %s renumbered to %s: the sheet already holds another task under that ID", old, new)
        self._renumbered[old] = new
        return self._get_local(new)

    def flush_outbox(self) -> int:
        """Push queued rows: one fresh read of the sheet, then the writes. Returns rows still queued."""
        ids = [r[0] for r in self._db.execute("SELECT task_id FROM outbox ORDER BY queued_at, task_id")]
        if not ids or self.wb is None:
            return len(ids) if self.wb is not None else 0
        try:
            self._ensure_layout()
            rows = self.wb.read_all(TASKS_TAB)
        except Exception as e:  # network, quota, auth
            self._push_failed(e)
            return len(ids)
        index = {str(r[0]).strip(): (i, r) for i, r in enumerate(rows[1:], start=2)
                 if r and str(r[0]).strip()}
        new: list[Task] = []
        try:
            for tid in ids:
                try:
                    t = self._get_local(tid)
                except TaskError:
                    self._db.execute("DELETE FROM outbox WHERE task_id=?", (tid,))
                    continue
                hit = index.get(tid)
                if hit is not None and not self._same_task(hit[1], t):
                    t = self._renumber(t, list(index) + [x.id for x in new])
                    hit = None
                if hit is None:
                    new.append(t)
                else:
                    self.wb.update_row(TASKS_TAB, hit[0], t.to_row())
                    self._db.execute("DELETE FROM outbox WHERE task_id=?", (t.id,))
            if new:
                self.wb.append_rows(TASKS_TAB, [t.to_row() for t in new])
                for t in new:
                    self._db.execute("DELETE FROM outbox WHERE task_id=?", (t.id,))
        except Exception as e:
            self._push_failed(e)
        return self.pending_outbox()

    @staticmethod
    def _same_task(sheet_row: list[Any], local: Task) -> bool:
        sheet_created = parse_datetime(sheet_row[1]) if len(sheet_row) > 1 else None
        if sheet_created is None:
            return True  # cell emptied by hand: nothing to compare, update in place
        return abs(sheet_created - local.created) <= _SAME_TASK_TOLERANCE

    def pending_outbox(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]

    def sync(self) -> str:
        """Flush queued writes, then pull hand edits from the sheet. Returns sheet status."""
        if self.wb is None:
            self.sheet_status = "local-only"
            return self.sheet_status
        if self.flush_outbox():
            self.sheet_status = "unreachable"
            return self.sheet_status
        try:
            self._ensure_layout()
            rows = self.wb.read_all(TASKS_TAB)
        except Exception as e:
            log.warning("sheet read failed, using the local copy: %s", e)
            self.sheet_status = "unreachable"
            return self.sheet_status
        with self._tx():
            for row in rows[1:]:
                try:
                    sheet_t = Task.from_row(row)
                except Exception as e:  # one odd hand-edited row must not block the rest
                    log.warning("skipping unreadable sheet row %r: %s", row[:1], e)
                    continue
                if sheet_t is None:
                    continue
                try:
                    sheet_t.source_message = self._get_local(sheet_t.id).source_message
                except TaskError:
                    pass
                self._save_local(sheet_t)
        self.sheet_status = "ok"
        self._flush_ideas()
        return self.sheet_status

    # ------------------------------------------------------------------ commands
    def _parse_new(self, it: dict, today: date) -> dict:
        txt = str(it.get("text") or "").strip()
        if not txt:
            raise TaskError("task text is empty")
        status = it.get("status") or "open"
        if status not in ("open", "waiting"):
            raise TaskError("new tasks are 'open' or 'waiting'")
        raw_due = it.get("due_date")
        # S6: no date given -> today. A promise from someone else with no date has no deadline:
        # inventing "today" made the next morning say his deadline had passed.
        due = None if status == "waiting" else today
        if raw_due not in (None, ""):
            try:
                due = resolve_day(raw_due, today)       # «завтра», «пятница», «+3» are resolved here, not by the model
            except ValueError as e:
                raise TaskError(str(e)) from None
        return {"text": txt, "status": status, "due": due, "due_time": _norm_time(it.get("due_time")),
                "person": (str(it.get("person") or "").strip() or None)}

    def add_tasks(self, items: list[dict], source: str = "text", source_message: str = "") -> list[Task]:
        if not items:
            raise TaskError("no tasks given")
        today = self._today()
        parsed = [self._parse_new(it, today) for it in items]  # validate everything before saving anything
        created: list[Task] = []
        with self._tx():  # local first: durable before any network call
            for p in parsed:
                t = Task(id=self._next_id(), created=self._now(), text=p["text"], status=p["status"],
                         due_date=p["due"], due_time=p["due_time"], person=p["person"], first_due=p["due"],
                         source=source, source_message=source_message)
                self._save_local(t)
                self._event(t.id, "created", due=p["due"])
                created.append(t)
            self._enqueue(t.id for t in created)
        self.sync()
        return [self._get_local(self._renumbered.get(t.id, t.id)) for t in created]

    def update_task(self, task_id: str, *, status: str | None = None, due_date: str | None = None,
                    due_time: str | None = None, text: str | None = None, person: str | None = None,
                    corrected: bool | None = None) -> Task:
        if status is not None and status not in STATUSES:
            raise TaskError(f"unknown status {status!r}")
        if status == "moved" and due_date is None:
            raise TaskError("to move a task give due_date (YYYY-MM-DD); 'moved' is set automatically")
        self.sync()  # pick up hand edits before changing the row
        with self._tx():
            t = self._get_local(task_id)
            today = self._today()
            if text is not None:
                if not text.strip():
                    raise TaskError("task text is empty")
                t.text = text.strip()
            if person is not None:
                t.person = person.strip() or None
            if due_time is not None:
                t.due_time = _norm_time(due_time)
            if corrected:
                t.corrected = True
            if due_date is not None:
                try:
                    new_due = resolve_day(due_date, today)
                except ValueError as e:
                    raise TaskError(str(e)) from None
                if t.due_date and new_due > t.due_date and not corrected:
                    t.moves += 1
                    if t.status == "open":
                        t.status = "moved"
                    self._event(t.id, "moved", frm=t.due_date, to=new_due)
                elif corrected and t.moves == 0:
                    t.first_due = new_due  # fixing a misheard date is not a move
                t.due_date = new_due
            if status is not None and status != "moved":
                if status in CLOSED_STATUSES:
                    t.closed = today
                elif t.status in CLOSED_STATUSES:
                    t.closed = None  # reopened
                if status == "open" and t.moves > 0:
                    status = "moved"
                t.status = status
                self._event(t.id, status)
            t.updated_at = self._now()
            self._save_local(t)
            self._enqueue([task_id])
        if self.sheet_status == "ok":
            self.flush_outbox()
        return self._get_local(task_id)

    def roll_over(self) -> list[Task]:
        """S12: open items nobody decided on move to today and are marked moved.

        Only ever rolls to today. Looking at another day must not change anything.
        """
        day = self._today()
        self.sync()
        moved: list[Task] = []
        with self._tx():
            for t in self.all_local():
                if t.status in OPEN_STATUSES and t.due_date and t.due_date < day:
                    self._event(t.id, "auto_moved", frm=t.due_date, to=day)
                    t.due_date = day
                    t.moves += 1
                    t.status = "moved"
                    t.updated_at = self._now()
                    self._save_local(t)
                    moved.append(t)
            self._enqueue(t.id for t in moved)
        if moved and self.sheet_status == "ok":
            self.flush_outbox()
        return moved

    # ------------------------------------------------------------------ numbered lists
    def _record_list(self, kind: str, day: date, numbered: list[tuple[int, str]]) -> None:
        """Remember which number meant which task in the list that is about to be shown."""
        self._db.execute("INSERT INTO sent_lists(kind, day, ts, items) VALUES (?,?,?,?)",
                         (kind, day.isoformat(), self._now().strftime("%Y-%m-%d %H:%M"), json.dumps(numbered)))
        self._db.execute("DELETE FROM sent_lists WHERE seq NOT IN (SELECT seq FROM sent_lists ORDER BY seq DESC LIMIT 50)")

    def last_numbered_list(self) -> dict:
        """The numbered list the owner saw last, with each task as it stands now.

        Numbers never shift: "2" still means the task that was number 2 when the
        list was sent, even after number 1 was moved or closed.
        """
        self.sync()
        r = self._db.execute("SELECT kind, day, ts, items FROM sent_lists ORDER BY seq DESC LIMIT 1").fetchone()
        if r is None:
            return {"found": False, "items": [], "sheet_status": self.sheet_status}
        items = []
        for n, tid in json.loads(r["items"]):
            try:
                items.append({"n": n, **self._get_local(self._renumbered.get(tid, tid)).public()})
            except TaskError:
                continue
        return {"found": True, "kind": r["kind"], "day": r["day"], "sent_at": r["ts"], "items": items,
                "sheet_status": self.sheet_status}

    # ------------------------------------------------------------------ queries
    def find(self, query: str = "", statuses: list[str] | None = None,
             due_from: str | None = None, due_to: str | None = None, limit: int = 30) -> list[Task]:
        self.sync()
        self.materialise_repeats()
        q = query.lower().strip()
        dfrom, dto = resolve_day(due_from, self._today()), resolve_day(due_to, self._today())
        out = []
        for t in self.all_local():
            if statuses and t.status not in statuses:
                continue
            if q and q not in t.text.lower() and q not in (t.person or "").lower() and q != t.id.lower():
                continue
            if dfrom and (not t.due_date or t.due_date < dfrom):
                continue
            if dto and (not t.due_date or t.due_date > dto):
                continue
            out.append(t)
        return out[-max(1, limit):]

    def day_plan(self, day: date | None = None) -> dict:
        """Plan for a day. For today it first rolls over undecided items; any other day is read-only."""
        today = self._today()
        day = day or today
        if day == today:
            auto = self.roll_over()
        else:
            auto = []
            self.sync()
        self.materialise_repeats()
        tasks = self.all_local()
        due = [t for t in tasks if t.status in OPEN_STATUSES and t.due_date == day]
        timed = sorted([t for t in due if t.due_time], key=lambda t: t.due_time)
        untimed = [t for t in due if not t.due_time]
        groups = {
            "today": timed + [t for t in untimed if t.moves == 0],
            "carried_over": [t for t in untimed if t.moves > 0],
            # due or overdue first, then promises with no deadline (shown every morning until closed)
            "owed_to_me": [t for t in tasks if t.status == "waiting" and t.due_date and t.due_date <= day]
                          + [t for t in tasks if t.status == "waiting" and not t.due_date],
        }
        out: dict[str, Any] = {"day": day.isoformat(), "weekday": day.isoweekday(), "is_today": day == today}
        numbered: list[tuple[int, str]] = []
        for name, group in groups.items():
            out[name] = []
            for t in group:
                numbered.append((len(numbered) + 1, t.id))
                out[name].append({"n": len(numbered), **t.public()})
        self._record_list("morning", day, numbered)
        out.update(auto_moved_ids=[t.id for t in auto], sheet_status=self.sheet_status)
        return out

    def day_summary(self, day: date | None = None) -> dict:
        day = day or self._today()
        self.sync()
        tasks = self.all_local()
        by_id = {t.id: t for t in tasks}
        done = [t for t in tasks if t.status == "done" and t.closed == day]
        dropped = [t for t in tasks if t.status == "dropped" and t.closed == day]
        not_done = [t for t in tasks if t.status in OPEN_STATUSES and t.due_date and t.due_date <= day]
        added = [t for t in tasks if t.created.date() == day]
        owed_due = [t for t in tasks if t.status == "waiting" and t.due_date and t.due_date <= day]
        moved_ids = {r["task_id"] for r in self._db.execute("SELECT task_id, ts FROM events WHERE kind='moved'")
                     if parse_date(r["ts"]) == day}
        moved = [by_id[i] for i in sorted(moved_ids)
                 if i in by_id and by_id[i].status in OPEN_STATUSES and by_id[i].due_date and by_id[i].due_date > day]
        numbered = [(n, t.id) for n, t in enumerate(not_done, start=1)]
        self._record_list("evening", day, numbered)
        return {
            "day": day.isoformat(),
            "weekday": day.isoweekday(),
            "done": [t.public() for t in done],
            "dropped": [t.public() for t in dropped],
            "moved_today": [t.public() for t in moved],
            "not_done": [{"n": n, **t.public()} for (n, _), t in zip(numbered, not_done)],
            "added_today": [t.public() for t in added],
            "owed_to_me_due": [t.public() for t in owed_due],
            "decide_for_each_not_done": ["tomorrow", "another date", "drop"],
            "sheet_status": self.sheet_status,
        }

    def week_digest(self, week_start: date | None = None) -> dict:
        """S13: done, moved to next week, dropped, still waiting — with counts.

        Week = Monday..Sunday containing `week_start` (default: the current week).
        """
        self.sync()
        ref = week_start or self._today()
        ws = ref - timedelta(days=ref.weekday())
        we = ws + timedelta(days=7)
        tasks = {t.id: t for t in self.all_local()}
        in_week = lambda d: d is not None and ws <= d < we  # noqa: E731

        moved_ids = set()
        for r in self._db.execute("SELECT task_id, ts, kind FROM events WHERE kind IN ('moved','auto_moved')"):
            if in_week(parse_date(r["ts"])):
                moved_ids.add(r["task_id"])

        done = [t for t in tasks.values() if t.status == "done" and in_week(t.closed)]
        dropped = [t for t in tasks.values() if t.status == "dropped" and in_week(t.closed)]
        moved_next = [t for t in tasks.values()
                      if t.status in OPEN_STATUSES and t.due_date and t.due_date >= we
                      and (t.id in moved_ids or in_week(t.first_due))]
        open_this_week = [t for t in tasks.values()
                          if t.status in OPEN_STATUSES and t.due_date and t.due_date < we
                          and t.id not in {m.id for m in moved_next}]
        waiting = [t for t in tasks.values() if t.status == "waiting"]
        touched = {t.id for t in done + dropped + moved_next + open_this_week}
        known = {t.id for t in done + dropped + moved_next}
        return {
            "week_start": ws.isoformat(), "week_end": (we - timedelta(days=1)).isoformat(),
            "counts": {"done": len(done), "moved_to_next_week": len(moved_next),
                       "dropped": len(dropped), "still_open": len(open_this_week),
                       "waiting_on_others": len(waiting)},
            "done": [t.public() for t in done],
            "moved_to_next_week": [t.public() for t in moved_next],
            "dropped": [t.public() for t in dropped],
            "still_open": [t.public() for t in open_this_week],
            "waiting_on_others": [t.public() for t in waiting],
            "known_outcome_share": round(len(known) / len(touched), 3) if touched else None,
            "sheet_status": self.sheet_status,
        }

    def stats(self, days: int = 30) -> dict:
        """Success measures that come from the task store."""
        today = self._today()
        start = today - timedelta(days=days - 1)
        tasks = self.all_local()
        recent = [t for t in tasks if t.created.date() >= start]
        capture_days = {t.created.date() for t in recent}
        return {
            "window_days": days,
            "capture_days": len(capture_days),
            "tasks_captured": len(recent),
            "corrected_share": round(sum(t.corrected for t in recent) / len(recent), 3) if recent else None,
            "outbox_pending": self.pending_outbox(),
            "ideas_not_in_sheet": self._db.execute("SELECT COUNT(*) FROM ideas WHERE sheet_written=0").fetchone()[0],
        }

    # ------------------------------------------------------------------ idea notes (S16)
    # ------------------------------------------------------------------ notes
    def save_note(self, text: str, topic: str = "") -> dict:
        """A fact to keep, not a thing to do: it never shows in a plan and never rolls over."""
        text = (text or "").strip()
        if not text:
            raise TaskError("note text is empty")
        cur = self._db.execute("INSERT INTO notes(ts, text, topic) VALUES (?,?,?)",
                               (self._now().strftime("%Y-%m-%d %H:%M"), text, (topic or "").strip()))
        return {"n": cur.lastrowid, "text": text, "topic": (topic or "").strip()}

    def find_notes(self, query: str = "", limit: int = 20) -> list[dict]:
        words = [w for w in (query or "").lower().split() if len(w) > 2]
        out = []
        for r in self._db.execute("SELECT seq, ts, text, topic FROM notes ORDER BY seq DESC"):
            hay = (r["text"] + " " + (r["topic"] or "")).lower()
            if all(w[:5] in hay for w in words):        # by word stems: «теннисный клуб» finds «теннисном клубе»
                out.append({"n": r["seq"], "saved": r["ts"], "text": r["text"], "topic": r["topic"] or ""})
            if len(out) >= limit:
                break
        return out

    # ------------------------------------------------------------------ repeats
    def add_repeat(self, text: str, every: str, day: int, due_time: str | None = None, person: str | None = None) -> dict:
        text = (text or "").strip()
        if not text:
            raise TaskError("task text is empty")
        if every not in ("month", "week"):
            raise TaskError("every must be 'month' or 'week'")
        if (every == "month" and not 1 <= int(day) <= 31) or (every == "week" and not 0 <= int(day) <= 6):
            raise TaskError("day: 1-31 for a month, 0 (Monday) to 6 (Sunday) for a week")
        first = _next_occurrence(every, int(day), self._today() - timedelta(days=1))    # today counts
        cur = self._db.execute(
            "INSERT INTO repeats(created, text, person, due_time, every, day, next) VALUES (?,?,?,?,?,?,?)",
            (self._now().strftime("%Y-%m-%d %H:%M"), text, (person or "").strip() or None, _norm_time(due_time),
             every, int(day), first.isoformat()))
        self.materialise_repeats()
        return next(r for r in self.list_repeats() if r["repeat_id"] == cur.lastrowid)

    def list_repeats(self) -> list[dict]:
        return [{"repeat_id": r["id"], "text": r["text"], "person": r["person"], "due_time": r["due_time"],
                 "every": r["every"], "day": r["day"], "next_not_yet_created": r["next"]}
                for r in self._db.execute("SELECT * FROM repeats WHERE active=1 ORDER BY id")]

    def stop_repeat(self, repeat_id: int) -> bool:
        return self._db.execute("UPDATE repeats SET active=0 WHERE id=? AND active=1", (int(repeat_id),)).rowcount == 1

    def materialise_repeats(self) -> int:
        """Create the ordinary tasks of every repeating one, up to five weeks ahead. Safe to call often."""
        horizon, made = self._today() + timedelta(days=REPEAT_AHEAD_DAYS), 0
        for r in self._db.execute("SELECT * FROM repeats WHERE active=1").fetchall():
            nxt = parse_date(r["next"])
            while nxt and nxt <= horizon:
                following = _next_occurrence(r["every"], r["day"], nxt)
                # the pointer moves first: a crash between the two writes loses one occurrence, never doubles it
                self._db.execute("UPDATE repeats SET next=? WHERE id=?", (following.isoformat(), r["id"]))
                if nxt >= self._today():
                    self.add_tasks([{"text": r["text"], "due_date": nxt.isoformat(), "due_time": r["due_time"],
                                     "person": r["person"]}], source="text", source_message=f"repeat {r['id']}")
                    made += 1
                nxt = following
        return made

    def save_idea(self, idea: str, findings: str, next_steps: str) -> dict:
        """Keep the note locally first, then copy it to the Идеи tab (retried on later calls)."""
        if not idea.strip():
            raise TaskError("idea text is empty")
        self._db.execute("INSERT INTO ideas(ts, idea, findings, next_steps) VALUES (?,?,?,?)",
                         (self._now().strftime("%Y-%m-%d %H:%M"), idea.strip(), findings.strip(), next_steps.strip()))
        self.sync()
        pending = self._db.execute("SELECT COUNT(*) FROM ideas WHERE sheet_written=0").fetchone()[0]
        return {"saved": True, "in_sheet": self.wb is not None and pending == 0, "sheet_status": self.sheet_status}

    def _flush_ideas(self) -> None:
        rows = self._db.execute("SELECT seq, ts, idea, findings, next_steps FROM ideas WHERE sheet_written=0 ORDER BY seq").fetchall()
        if not rows or self.wb is None:
            return
        try:
            self.wb.append_rows(IDEAS_TAB, [[parse_date(r["ts"]), text(r["idea"]), text(r["findings"]),
                                             text(r["next_steps"])] for r in rows])
            self._db.execute(f"UPDATE ideas SET sheet_written=1 WHERE seq IN ({','.join('?' * len(rows))})",
                             [r["seq"] for r in rows])
        except Exception as e:
            log.warning("idea notes stay local for now: %s", e)


def _next_occurrence(every: str, day: int, after: date) -> date:
    """The first date of the rule that is later than `after`."""
    if every == "week":                     # day: 0 = Monday … 6 = Sunday
        return after + timedelta(days=(day - after.weekday()) % 7 or 7)
    d = month_day(after.year, after.month, day)
    if d > after:
        return d
    y, m = (after.year + 1, 1) if after.month == 12 else (after.year, after.month + 1)
    return month_day(y, m, day)


def _norm_time(v: Any) -> str | None:
    if v in (None, ""):
        return None
    s = str(v).strip().replace(".", ":")
    for fmt in ("%H:%M", "%H"):
        try:
            return datetime.strptime(s, fmt).strftime("%H:%M")
        except ValueError:
            pass
    raise TaskError(f"cannot read time {v!r}; use HH:MM")
