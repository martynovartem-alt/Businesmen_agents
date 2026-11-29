"""Google Sheet access with a fixed, versioned layout.

The sheet is read by the client, so tab names, headers and status words are
in Russian. Rules (PRD, "Rules for the tool"):
- missing tabs and header rows are created on first launch;
- tasks are found by ID, never by row number;
- a row is re-read before it is written;
- report rows are only ever appended;
- dates are written as real dates (USER_ENTERED), in the client's time zone;
- a hidden `_meta` tab holds the layout version.

Security: cells are written with USER_ENTERED so that dates become real dates.
That mode also evaluates formulas, so every free-text value (task text, person,
idea notes, names from YCLIENTS) is wrapped in `Text` and written with a leading
apostrophe, which makes Sheets store it as plain text. Without this a task such
as `=IMPORTDATA("https://...")` would run as a formula inside the client's sheet.

Connection: `GoogleWorkbook` connects on first use, never in its constructor,
so a Google outage at start-up surfaces inside the caller's normal error path
(local save + retry queue) instead of breaking the tool.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Callable, Protocol

LAYOUT_VERSION = 1

TASKS_TAB = "Задачи"
DAY_TAB = "День"
WEEK_TAB = "Неделя"
MONTH_TAB = "Месяц"
IDEAS_TAB = "Идеи"
FEED_TAB = "Точки по дням"     # daily results from the franchise bot (feed mode), one row per branch and day
META_TAB = "_meta"

TASK_HEADERS = [
    "№", "Создано", "Задача", "Статус", "Срок", "Время", "Кто",
    "Первый срок", "Переносов", "Закрыта", "Источник", "Исправлено",
]

LAYOUT: dict[str, list[str]] = {
    TASKS_TAB: TASK_HEADERS,
    DAY_TAB: ["Дата", "Точка", "Загрузка %", "Новых записей", "Онлайн",
              "Через администратора", "День в день", "Заранее", "Не пришли"],
    WEEK_TAB: ["Неделя с", "Точка", "Мастер", "Заполняемость %", "Визитов",
               "Новых клиентов", "Не пришли", "Записей онлайн", "Записей через администратора"],
    MONTH_TAB: ["Месяц", "Точка", "Мастер", "Возвращаемость %", "Заполняемость %",
                "Средний чек", "Новых клиентов", "Допуслуги"],
    IDEAS_TAB: ["Дата", "Идея", "Что выяснили", "Следующие шаги"],
    FEED_TAB: ["Дата", "Точка", "Доход", "Услуги", "Товары", "Допуслуги", "Средний чек", "Заполненность %",
               "Записей", "Завершено", "Отменено", "Клиентов", "Повторных", "Новых", "Записалось за день"],
}


class Workbook(Protocol):
    """Minimal surface the tools need. Row indexes are 1-based sheet rows."""

    def ensure_layout(self) -> None: ...
    def ensure_tab(self, tab: str) -> None: ...
    def read_all(self, tab: str) -> list[list[Any]]: ...
    def append_rows(self, tab: str, rows: list[list[Any]]) -> None: ...
    def update_row(self, tab: str, row_index: int, values: list[Any]) -> None: ...


# ---------------------------------------------------------------- value codecs

_SHEETS_EPOCH = date(1899, 12, 30)


class Text(str):
    """Free text from a person or another system. Always stored as text, never parsed by Sheets."""


def text(value: Any) -> Text:
    return Text("" if value is None else str(value))


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")


def to_cell(value: Any) -> Any:
    """Python value -> what we send with USER_ENTERED."""
    if value is None:
        return ""
    if isinstance(value, Text):
        return "'" + value if value else ""   # leading apostrophe = "this is text"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "да" if value else ""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value                    # belt and braces for any string not marked Text
    return value


def parse_date(value: Any) -> date | None:
    """Accept ISO, Russian dd.mm.yyyy, or a Sheets serial number."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)):
        return _SHEETS_EPOCH + timedelta(days=int(value))
    s = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def parse_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        # whole seconds: a serial is a float number of days and must not drift by a minute
        return datetime.combine(_SHEETS_EPOCH, datetime.min.time()) + timedelta(seconds=round(float(value) * 86400))
    s = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def parse_time(value: Any) -> str | None:
    """Return HH:MM or None. Sheets may hand back a day fraction."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) and 0 <= float(value) < 1:
        minutes = round(float(value) * 24 * 60)
        return f"{minutes // 60:02d}:{minutes % 60:02d}"
    s = str(value).strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).strftime("%H:%M")
        except ValueError:
            pass
    return None


# ---------------------------------------------------------------- implementations

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ISO_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")
_CLOCK = re.compile(r"\d{1,2}:\d{2}")
_NUMBER = re.compile(r"-?\d+(\.\d+)?")


def _as_sheets_stores(v: Any) -> Any:
    """What Google returns (UNFORMATTED_VALUE) for a value sent with USER_ENTERED."""
    if not isinstance(v, str):
        return v
    if v.startswith("'"):
        return v[1:]                                    # forced text
    if v.startswith(("=", "+")):
        return "#FORMULA!"                              # Sheets would evaluate this
    if _ISO_DATETIME.fullmatch(v):
        d = datetime.strptime(v, "%Y-%m-%d %H:%M")
        return (d.date() - _SHEETS_EPOCH).days + (d.hour * 60 + d.minute) / 1440
    if _ISO_DATE.fullmatch(v):
        return (date.fromisoformat(v) - _SHEETS_EPOCH).days
    if _CLOCK.fullmatch(v):
        h, m = map(int, v.split(":"))
        return (h * 60 + m) / 1440
    if _NUMBER.fullmatch(v):
        return float(v) if "." in v else int(v)
    return v


class MemoryWorkbook:
    """In-memory workbook for development and tests.

    Mirrors what the Google one does to values: USER_ENTERED on the way in
    (dates and times become serial numbers, a leading apostrophe forces text,
    a leading `=` would be a formula) and UNFORMATTED_VALUE on the way out.
    """

    def __init__(self) -> None:
        self.tabs: dict[str, list[list[Any]]] = {}
        self.fail = False  # set True to simulate Google being unreachable
        self.calls = 0     # network round trips, for tests

    def _check(self) -> None:
        self.calls += 1
        if self.fail:
            raise ConnectionError("simulated: Google Sheets unreachable")

    @staticmethod
    def _row(values: list[Any]) -> list[Any]:
        return [_as_sheets_stores(to_cell(v)) for v in values]

    def ensure_layout(self) -> None:
        self._check()
        for tab, headers in LAYOUT.items():
            if tab not in self.tabs or not self.tabs[tab]:
                self.tabs[tab] = [list(headers)]
        self.tabs.setdefault(META_TAB, [["layout_version", LAYOUT_VERSION]])

    def ensure_tab(self, tab: str) -> None:
        self._check()
        if tab not in self.tabs or not self.tabs[tab]:
            self.tabs[tab] = [list(LAYOUT[tab])]

    def read_all(self, tab: str) -> list[list[Any]]:
        self._check()
        return [list(r) for r in self.tabs.get(tab, [])]

    def append_rows(self, tab: str, rows: list[list[Any]]) -> None:
        self._check()
        self.tabs.setdefault(tab, []).extend([self._row(r) for r in rows])

    def update_row(self, tab: str, row_index: int, values: list[Any]) -> None:
        self._check()
        self.tabs[tab][row_index - 1] = self._row(values)


class GoogleWorkbook:
    """gspread-backed workbook, authenticated with a service account.

    Nothing touches the network until the first call. Every call has a timeout,
    and after a failure the connection is dropped so the next call reconnects.
    """

    TIMEOUT = (5, 15)  # seconds: connect, read

    def __init__(self, sheet_id: str, key_path: str) -> None:
        self._sheet_id = sheet_id
        self._key_path = key_path
        self._sh = None

    def _book(self):
        if self._sh is None:
            import gspread  # imported lazily so tests run without Google

            gc = gspread.service_account(filename=self._key_path)
            gc.set_timeout(self.TIMEOUT)
            self._sh = gc.open_by_key(self._sheet_id)
        return self._sh

    def _call(self, fn: Callable[[Any], Any]) -> Any:
        try:
            return fn(self._book())
        except Exception:
            self._sh = None
            raise

    def ensure_layout(self) -> None:
        self._call(self._ensure_layout)

    @staticmethod
    def _ensure_layout(sh) -> None:
        import gspread

        existing = {ws.title: ws for ws in sh.worksheets()}
        for tab, headers in LAYOUT.items():
            ws = existing.get(tab)
            if ws is None:
                ws = sh.add_worksheet(title=tab, rows=1000, cols=max(len(headers), 10))
            first = ws.row_values(1)
            if not first:
                ws.update([headers], "A1", value_input_option="RAW")
                ws.freeze(rows=1)
        if META_TAB not in existing:
            meta = sh.add_worksheet(title=META_TAB, rows=10, cols=2)
            meta.update([["layout_version", LAYOUT_VERSION]], "A1")
            try:
                sh.batch_update({"requests": [{"updateSheetProperties": {
                    "properties": {"sheetId": meta.id, "hidden": True}, "fields": "hidden"}}]})
            except gspread.exceptions.APIError:
                pass
        # remove the default empty sheet a new spreadsheet comes with
        for title in ("Sheet1", "Лист1"):
            ws = existing.get(title)
            if ws is not None and not any(ws.get_all_values()):
                try:
                    sh.del_worksheet(ws)
                except Exception:
                    pass

    def ensure_tab(self, tab: str) -> None:
        """Create one tab with its header row if it is missing. Touches nothing else in the spreadsheet,
        so it is safe on a sheet that belongs to someone else's reports."""
        def one(sh) -> None:
            headers = LAYOUT[tab]
            ws = next((w for w in sh.worksheets() if w.title == tab), None)
            if ws is None:
                ws = sh.add_worksheet(title=tab, rows=1000, cols=max(len(headers), 10))
            if not ws.row_values(1):
                ws.update([headers], "A1", value_input_option="RAW")
                ws.freeze(rows=1)
        self._call(one)

    def read_all(self, tab: str) -> list[list[Any]]:
        return self._call(lambda sh: sh.worksheet(tab).get_all_values(
            value_render_option="UNFORMATTED_VALUE"))

    def append_rows(self, tab: str, rows: list[list[Any]]) -> None:
        cells = [list(map(to_cell, r)) for r in rows]
        self._call(lambda sh: sh.worksheet(tab).append_rows(cells, value_input_option="USER_ENTERED"))

    def update_row(self, tab: str, row_index: int, values: list[Any]) -> None:
        cells = [list(map(to_cell, values))]
        self._call(lambda sh: sh.worksheet(tab).update(cells, f"A{row_index}",
                                                       value_input_option="USER_ENTERED"))


def open_workbook(sheet_id: str, key_path: str) -> Workbook:
    """Never raises and never touches the network: the workbook connects on first use."""
    if not sheet_id:
        return MemoryWorkbook()
    return GoogleWorkbook(sheet_id, key_path)
