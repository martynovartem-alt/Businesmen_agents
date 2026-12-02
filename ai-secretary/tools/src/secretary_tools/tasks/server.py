"""MCP server `tasks`: the secretary's task store.

The model never edits the sheet directly; every change goes through these
functions, which keep status, dates and move counts consistent.

Every tool returns a dict and never raises: a failure comes back as
{"ok": false, "error": ...} so the model can tell the owner plainly that the task
was not saved instead of guessing.
"""
from __future__ import annotations

import functools
import logging
from typing import Callable, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from .. import glossary
from ..config import load_config
from ..sheets import open_workbook, parse_date
from .store import TaskError, TaskStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s tasks %(message)s")
log = logging.getLogger(__name__)
mcp = FastMCP("tasks")

_store: TaskStore | None = None


def store() -> TaskStore:
    global _store
    if _store is None:
        cfg = load_config()
        # open_workbook does no network I/O; a Google outage shows up later as sheet_status
        wb = open_workbook(cfg.sheet_id, cfg.google_key_path) if cfg.sheet_id else None
        _store = TaskStore(cfg, wb)
    return _store


def safe(fn: Callable[..., dict]) -> Callable[..., dict]:
    """Turn any failure into {"ok": false, ...}. Bad input and internal errors are told apart."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs) -> dict:
        try:
            return fn(*args, **kwargs)
        except (TaskError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:  # database locked, disk full, a bug
            log.exception("%s failed", fn.__name__)
            return {"ok": False, "error": f"internal error ({type(e).__name__}); nothing was changed",
                    "instruction": "Retry once. If it fails again tell the owner in one sentence that it was not saved."}
    return wrapper


def _day(value: str | None):
    if value in (None, ""):
        return None
    d = parse_date(value)
    if d is None:
        raise TaskError(f"cannot read date {value!r}; use YYYY-MM-DD")
    return d


def is_transcript(message: str) -> bool:
    """Hermes hands a voice note to the model as its transcript wrapped in double quotes, nothing else."""
    t = (message or "").strip()
    if t.startswith("[Replying to:"):
        t = t.split("]\n", 1)[-1].strip()
    return len(t) > 2 and t[0] == '"' and t[-1] == '"'


class NewTask(BaseModel):
    text: str = Field(description="The task in the owner's words, cleaned of filler. Russian.")
    due_date: str | None = Field(None, description="YYYY-MM-DD. Omit to file under today; for 'waiting' omit when no deadline was said.")
    due_time: str | None = Field(None, description="HH:MM if the task has a clock time (meeting, call).")
    person: str | None = Field(None, description="Person involved, or who owes the owner something.")
    status: Literal["open", "waiting"] = Field(
        "open", description="'waiting' = someone else promised the owner something (S7).")


@mcp.tool()
@safe
def add_tasks(tasks: list[NewTask], source: Literal["voice", "text"] = "text",
              source_message: str = "") -> dict:
    """Save every task found in one message from the owner (one message may hold many tasks).

    Returns the saved tasks with their IDs. Confirm to the owner in one short line.
    `warnings` lists anything he should hear about, such as a date already in the past.
    """
    s = store()
    if is_transcript(source_message):
        source = "voice"                      # do not depend on the model noticing it was a voice note
    saved = s.add_tasks([t.model_dump() for t in tasks], source=source, source_message=source_message)
    today = s.cfg.today()
    warnings = [f"{t.id}: due date {t.due_date} is in the past — check the date with the owner"
                for t in saved if t.due_date and t.due_date < today]
    return {"ok": True, "saved": [t.public() for t in saved], "warnings": warnings,
            "sheet_status": s.sheet_status}


@mcp.tool()
@safe
def update_task(task_id: str,
                status: Literal["open", "done", "dropped", "waiting"] | None = None,
                due_date: str | None = None, due_time: str | None = None,
                text: str | None = None, person: str | None = None,
                corrected: bool = False) -> dict:
    """Change one task: mark done/dropped, move to a date (YYYY-MM-DD), fix text, time or person.

    To move a task pass due_date; the status becomes 'moved' by itself. Set corrected=true
    when the owner is fixing a capture you got wrong (a misheard name or date) — that is not a move.
    """
    s = store()
    t = s.update_task(task_id, status=status, due_date=due_date, due_time=due_time,
                      text=text, person=person, corrected=corrected)
    return {"ok": True, "task": t.public(), "sheet_status": s.sheet_status}


@mcp.tool()
@safe
def find_tasks(query: str = "", statuses: list[str] | None = None,
               due_from: str | None = None, due_to: str | None = None, limit: int = 30) -> dict:
    """Search tasks by words in the text or person, by status, and by due date range. Changes nothing."""
    s = store()
    _day(due_from), _day(due_to)  # reject unreadable dates instead of ignoring them
    found = s.find(query, statuses, due_from, due_to, limit)
    return {"ok": True, "tasks": [t.public() for t in found], "sheet_status": s.sheet_status}


@mcp.tool()
@safe
def morning_plan(day: str | None = None) -> dict:
    """Plan for a day, each item with its list number `n` (use these numbers as they are).

    Without `day` (today): first moves undecided open items from earlier days to today.
    With another `day`: read-only view of that day, nothing is moved.
    """
    return {"ok": True, **store().day_plan(_day(day))}


@mcp.tool()
@safe
def evening_summary(day: str | None = None) -> dict:
    """Evening summary data: done, dropped, moved today, not done (numbered `n`), added today, owed to the owner."""
    return {"ok": True, **store().day_summary(_day(day))}


@mcp.tool()
@safe
def last_numbered_list() -> dict:
    """The numbered list the owner saw last (morning plan or evening summary), each task as it stands now.

    Use this when he answers by number ("1 завтра, 2 снять"). Numbers never shift:
    `n` still points at the task it pointed at when the list was sent.
    """
    return {"ok": True, **store().last_numbered_list()}


@mcp.tool()
@safe
def weekly_digest(week_start: str | None = None) -> dict:
    """Weekly task digest (Mon..Sun of the given date, default this week) with counts."""
    return {"ok": True, **store().week_digest(_day(week_start))}


@mcp.tool()
@safe
def task_stats(days: int = 30) -> dict:
    """Capture days, tasks captured, correction share, unsent sheet writes."""
    return {"ok": True, **store().stats(days)}


@mcp.tool()
@safe
def glossary_list() -> dict:
    """Names the assistant must spell correctly (masters, partners, suppliers, brands)."""
    return {"ok": True, "terms": glossary.load(store().cfg.glossary_path)}


@mcp.tool()
@safe
def glossary_add(canonical: str, variants: list[str] | None = None, kind: str = "") -> dict:
    """Add a name, or new misspellings of it, to the glossary. kind: master, partner, supplier, place, brand.

    A variant is a misspelling of that one name (4+ letters). Never add ordinary words:
    every later voice message has each variant replaced by the name.
    """
    return {"ok": True, "term": glossary.add(store().cfg.glossary_path, canonical, variants, kind)}


@mcp.tool()
@safe
def save_idea_note(idea: str, findings: str, next_steps: str) -> dict:
    """Save a one-screen brainstorm note (S16). Kept locally and copied to the Идеи tab of the sheet."""
    return {"ok": True, **store().save_idea(idea, findings, next_steps)}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
