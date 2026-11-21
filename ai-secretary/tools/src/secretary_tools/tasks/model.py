"""Task record and its mapping to the Задачи tab."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any

from ..sheets import TASK_HEADERS, parse_date, parse_datetime, parse_time, text

STATUSES = ("open", "done", "moved", "dropped", "waiting")
STATUS_RU = {"open": "открыта", "done": "сделана", "moved": "перенесена",
             "dropped": "снята", "waiting": "жду"}
STATUS_FROM_RU = {v: k for k, v in STATUS_RU.items()}
OPEN_STATUSES = ("open", "moved")          # still to do
CLOSED_STATUSES = ("done", "dropped")
SOURCE_RU = {"voice": "голос", "text": "текст"}
SOURCE_FROM_RU = {v: k for k, v in SOURCE_RU.items()}


@dataclass
class Task:
    id: str
    created: datetime
    text: str
    status: str = "open"
    due_date: date | None = None
    due_time: str | None = None      # "HH:MM"
    person: str | None = None
    first_due: date | None = None
    moves: int = 0
    closed: date | None = None
    source: str = "text"             # voice | text
    corrected: bool = False
    # local-only fields (not shown in the sheet)
    source_message: str = ""
    updated_at: datetime | None = None

    # ---- sheet mapping
    def to_row(self) -> list[Any]:
        # text and person are free text from the owner: forced to plain text in the sheet
        return [
            self.id, self.created, text(self.text), STATUS_RU[self.status], self.due_date,
            self.due_time or "", text(self.person or ""), self.first_due, self.moves,
            self.closed, SOURCE_RU.get(self.source, self.source), self.corrected,
        ]

    @classmethod
    def from_row(cls, row: list[Any]) -> "Task | None":
        row = list(row) + [""] * (len(TASK_HEADERS) - len(row))
        tid = str(row[0]).strip()
        if not tid:
            return None
        status_raw = str(row[3]).strip().lower()
        return cls(
            id=tid,
            created=parse_datetime(row[1]) or datetime.min,
            text=str(row[2]),
            status=STATUS_FROM_RU.get(status_raw, status_raw if status_raw in STATUSES else "open"),
            due_date=parse_date(row[4]),
            due_time=parse_time(row[5]),
            person=(str(row[6]).strip() or None),
            first_due=parse_date(row[7]),
            moves=_int(row[8]),
            closed=parse_date(row[9]),
            source=SOURCE_FROM_RU.get(str(row[10]).strip(), "text"),
            corrected=str(row[11]).strip().lower() in ("да", "true", "1", "yes"),
        )

    # ---- views
    def public(self) -> dict[str, Any]:
        """What the model sees."""
        d = asdict(self)
        d.pop("source_message", None)
        d.pop("updated_at", None)
        for k in ("due_date", "first_due", "closed"):
            d[k] = d[k].isoformat() if d[k] else None
        d["created"] = self.created.strftime("%Y-%m-%d %H:%M")
        d["status_ru"] = STATUS_RU[self.status]
        return d


def _int(value: Any) -> int:
    """Move count from the sheet; a hand-typed non-number counts as 0 instead of breaking the sync."""
    try:
        return max(0, int(float(str(value).strip() or 0)))
    except ValueError:
        return 0
