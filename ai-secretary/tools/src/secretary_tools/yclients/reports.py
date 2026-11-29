"""Report engine: computes reports from a BookingSource, stores them locally, copies them to the sheet.

Which numbers are frozen and which are live does not depend on any flag the
model passes; it depends only on whether the period is over.

  Closed period (it ended before today): computed once, stored, and served from
  the store afterwards, so the same question always gets the same numbers (Y11).
  Its rows are appended to the sheet exactly once.

  Open period (today, the running week or month): computed live on every call
  and marked `as_of`. It is never served from the store as if it were final and
  never copied to the sheet, because a partial row in an append-only sheet would
  stay there for good.

  Browser mode (YCLIENTS_MODE=browser): nothing is computed here. Finished weeks
  and months arrive as files of totals from an outside collector (imported.py);
  they are checked, stored and copied to the sheet like any closed period. Today's
  load and today's bookings do not exist in this mode.

  Settling: when an open period was reported and has since ended, the next call
  computes its final numbers and writes its sheet rows. Sheet copies that failed
  are retried the same way. So the День row for a day appears at the first
  report call of the next morning, with that day's final numbers.

Y12: on any failure — source unreachable, unexpected data, an internal error —
the result is {"available": false, ...} and carries no numbers.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from calendar import monthrange
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from ..config import ClientConfig
from ..sheets import DAY_TAB, MONTH_TAB, WEEK_TAB, Workbook, text
from . import imported
from . import metrics as m
from .model import NO_SHOW, Booking, ReportUnavailable
from .source import MOCK_COMPANIES, BookingSource

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
  kind TEXT, key TEXT, payload TEXT, computed_at TEXT, sheet_written INTEGER DEFAULT 0,
  period_end TEXT, final INTEGER DEFAULT 0,
  PRIMARY KEY (kind, key)
);
"""
MOCK_BANNER = "ТЕСТОВЫЕ ДАННЫЕ, не из YCLIENTS"
_MONTH = re.compile(r"(\d{4})-(\d{1,2})")


class BadRequest(ValueError):
    """The caller asked for a period that cannot be reported (unreadable or in the future)."""


def _month_bounds(ym: str) -> tuple[date, date]:
    mt = _MONTH.fullmatch(str(ym).strip())
    if not mt or not 1 <= int(mt.group(2)) <= 12:
        raise BadRequest(f"month must look like YYYY-MM, got {ym!r}")
    y, mo = int(mt.group(1)), int(mt.group(2))
    return date(y, mo, 1), date(y, mo, monthrange(y, mo)[1])


def _day(value: str | None, default: date) -> date:
    if value in (None, ""):
        return default
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise BadRequest(f"date must look like YYYY-MM-DD, got {value!r}") from None


def _shift_month(d: date, months: int) -> date:
    y, mo = d.year, d.month + months
    while mo <= 0:
        mo += 12
        y -= 1
    while mo > 12:
        mo -= 12
        y += 1
    return date(y, mo, 1)


class ReportEngine:
    SETTLE_PER_CALL = 2

    def __init__(self, cfg: ClientConfig, source: BookingSource, workbook: Workbook | None = None,
                 db_path: Path | None = None):
        self.cfg = cfg
        self.src = source
        self.wb = workbook
        self._db = sqlite3.connect(db_path or cfg.data_dir / "reports.db", timeout=15, isolation_level=None)
        self._db.executescript(SCHEMA)
        have = {r[1] for r in self._db.execute("PRAGMA table_info(reports)")}
        if "period_end" not in have:   # store created by an earlier version: its rows count as final
            self._db.execute("ALTER TABLE reports ADD COLUMN period_end TEXT")
            self._db.execute("ALTER TABLE reports ADD COLUMN final INTEGER DEFAULT 1")
        self._cache: dict[tuple, Any] = {}
        self._settling = False
        self._layout_ready = False
        self._sheet_rows: dict[str, Callable[[dict], tuple[str, list[list]]]] = {
            "monthly": self._month_rows, "weekly": self._week_rows, "day_bookings": self._day_rows}

    # ------------------------------------------------------------------ plumbing
    @property
    def is_mock(self) -> bool:
        return self.cfg.yclients.mode == "mock"

    @property
    def is_browser(self) -> bool:
        return self.cfg.yclients.mode == "browser"

    @property
    def companies(self) -> dict[int, str]:
        if self.cfg.yclients.companies:
            return self.cfg.yclients.companies
        if self.is_mock:
            return MOCK_COMPANIES
        raise ReportUnavailable("no YCLIENTS locations are configured (yclients.companies in client.yaml)")

    def _bookings(self, cid: int, start: date, end: date) -> list[Booking]:
        key = ("b", cid, start, end)
        if key not in self._cache:
            self._cache[key] = self.src.bookings(cid, start, end)
        return self._cache[key]

    def _staff(self, cid: int) -> dict[int, str]:
        key = ("s", cid)
        if key not in self._cache:
            self._cache[key] = self.src.staff(cid)
        return self._cache[key]

    def _working(self, cid: int, sid: int, start: date, end: date) -> int:
        return sum(self.src.working_minutes(cid, sid, start, end).values())

    def _stored_final(self, kind: str, key: str) -> dict | None:
        r = self._db.execute("SELECT payload FROM reports WHERE kind=? AND key=? AND final=1", (kind, key)).fetchone()
        return json.loads(r[0]) if r else None

    def _store(self, kind: str, key: str, payload: dict, period_end: date, final: bool) -> None:
        self._db.execute(
            """INSERT INTO reports(kind, key, payload, computed_at, sheet_written, period_end, final)
               VALUES (?,?,?,?,0,?,?)
               ON CONFLICT(kind, key) DO UPDATE SET payload=excluded.payload, computed_at=excluded.computed_at,
               period_end=excluded.period_end, final=excluded.final""",
            (kind, key, json.dumps(payload, ensure_ascii=False), payload["computed_at"],
             period_end.isoformat(), int(final)))

    def _unavailable(self, kind: str, key: str, reason: str, **extra: Any) -> dict:
        instruction = extra.pop(
            "instruction", "Tell the owner in one sentence that this report is unavailable right now. Show no numbers.")
        return {"available": False, "kind": kind, "key": key, "reason": reason, **extra, "instruction": instruction}

    def _not_supported(self, kind: str, key: str) -> dict:
        return self._unavailable(
            kind, key, "today's load and today's bookings are not collected in this mode", not_supported=True,
            instruction="Leave this block out of a scheduled message without comment. If the owner asked for it "
                        "directly, say in one sentence that today's numbers are not collected yet, and name what is: "
                        "the weekly and monthly reports (browser mode) or yesterday's result and the weekly "
                        "summary (feed mode). Show no numbers.")

    def _run_imported(self, kind: str, key: str, period: tuple[date, date], load: Callable[[], dict]) -> dict:
        """Browser mode: serve a finished period from the collector's file, or from the store once it is there."""
        self._settle()
        start, end = period
        today = self.cfg.today()
        if end >= today:
            return self._unavailable(
                kind, key, "this period is not over yet; in browser mode only finished weeks and months exist",
                not_collected=True, bad_request=start > today,
                instruction="Tell the owner in one sentence that this period is not over yet and that the report "
                            "comes after it ends. Show no numbers.")
        stored = self._stored_final(kind, key)
        if stored is not None and stored.get("data_source") != imported.DATA_SOURCE:
            # left by another mode (mock, live): not served here, and the real rows still have to reach the sheet
            self._db.execute("UPDATE reports SET sheet_written=0 WHERE kind=? AND key=?", (kind, key))
            stored = None
        try:
            payload = load()
        except ReportUnavailable as e:
            if stored is not None:      # the file was tidied away or a newer copy is broken: keep the stored report
                if not isinstance(e, imported.NotCollected):
                    log.warning("import for %s/%s ignored, serving the stored report: %s", kind, key, e)
                stored["from_store"] = True
                return stored
            return self._unavailable(
                kind, key, str(e), not_collected=True,
                instruction="Tell the owner in one sentence that this report has not been collected yet and that "
                            "it will come as soon as it is. Show no numbers.")
        except Exception as e:
            log.exception("import %s/%s failed", kind, key)
            return self._unavailable(kind, key, f"internal error ({type(e).__name__})")
        if stored is not None and stored.get("collected_at") == payload["collected_at"]:
            stored["from_store"] = True
            return stored
        payload.update(available=True, kind=kind, key=key, period_closed=True,
                       computed_at=self.cfg.now().strftime("%Y-%m-%d %H:%M"), data_source=imported.DATA_SOURCE)
        self._store(kind, key, payload, end, final=True)
        self._mirror(kind, key, payload)   # appended once; a later re-collection updates the store, not the sheet
        return payload

    def _run(self, kind: str, key: str, period: tuple[date, date], compute: Callable[[], dict],
             refresh: bool = False) -> dict:
        self._settle()
        today = self.cfg.today()
        start, end = period
        if start > today and kind != "day_load":   # tomorrow's load is a fair question; the rest has no data yet
            return self._unavailable(kind, key, "that period has not started yet", bad_request=True)
        closed = end < today
        if closed and not refresh:
            stored = self._stored_final(kind, key)
            if stored is not None:
                stored["from_store"] = True
                return stored
        self._cache.clear()
        try:
            payload = compute()
        except ReportUnavailable as e:
            return self._unavailable(kind, key, str(e))
        except Exception as e:  # anything unexpected is "unavailable", never a half-built report
            log.exception("report %s/%s failed", kind, key)
            return self._unavailable(kind, key, f"internal error ({type(e).__name__})")
        payload.update(available=True, kind=kind, key=key, period_closed=closed,
                       computed_at=self.cfg.now().strftime("%Y-%m-%d %H:%M"),
                       data_source="mock" if self.is_mock else "yclients")
        if self.is_mock:
            payload["warning"] = f"{MOCK_BANNER}. Say so whenever you show these numbers."
        if closed:
            self._store(kind, key, payload, end, final=True)
            self._mirror(kind, key, payload)
        else:
            payload["as_of"] = payload["computed_at"]
            payload["note"] = "This period is still running: live numbers as of `as_of`. Mention the time."
            if kind in self._sheet_rows:   # remember it, so its final numbers reach the sheet once it has ended
                self._store(kind, key, payload, end, final=False)
        return payload

    def _settle(self) -> None:
        """Finish what earlier calls left open: periods that have ended since, and failed sheet copies."""
        if self._settling:
            return
        self._settling = True
        try:
            today = self.cfg.today().isoformat()
            ended = self._db.execute(
                "SELECT kind, key FROM reports WHERE final=0 AND period_end < ? ORDER BY period_end LIMIT ?",
                (today, self.SETTLE_PER_CALL)).fetchall()
            for kind, key in ended:
                fn = {"monthly": self.monthly, "weekly": self.weekly, "day_bookings": self.day_bookings}.get(kind)
                if fn is None:
                    self._db.execute("DELETE FROM reports WHERE kind=? AND key=?", (kind, key))
                elif not fn(key).get("available"):
                    break  # the source is down: leave it for a later call
            if self.wb is not None:
                for kind, key, payload in self._db.execute(
                        "SELECT kind, key, payload FROM reports WHERE final=1 AND sheet_written=0 LIMIT 10").fetchall():
                    if not self._mirror(kind, key, json.loads(payload)):
                        break  # Google is down: one failed attempt per call is enough
        finally:
            self._settling = False

    def _mirror(self, kind: str, key: str, payload: dict) -> bool:
        """Append a final report's rows to the sheet, once per (kind, key). False = could not write."""
        rows_fn = self._sheet_rows.get(kind)
        if self.wb is None or rows_fn is None:
            return True
        r = self._db.execute("SELECT sheet_written FROM reports WHERE kind=? AND key=? AND final=1",
                             (kind, key)).fetchone()
        if r is None or r[0]:
            return True
        try:
            if not self._layout_ready:
                self.wb.ensure_layout()
                self._layout_ready = True
            tab, rows = rows_fn(payload)
            if rows:
                self.wb.append_rows(tab, rows)
            self._db.execute("UPDATE reports SET sheet_written=1 WHERE kind=? AND key=?", (kind, key))
            return True
        except Exception as e:
            log.warning("sheet copy of %s/%s failed, will retry: %s", kind, key, e)
            return False

    # ------------------------------------------------------------------ monthly (Y5, Y6)
    def monthly(self, month: str | None = None, refresh: bool = False) -> dict:
        try:
            if month in (None, ""):
                month = _shift_month(self.cfg.today().replace(day=1), -1).strftime("%Y-%m")
            start, end = _month_bounds(month)
        except BadRequest as e:
            return self._unavailable("monthly", str(month), str(e), bad_request=True)
        key = f"{start.year}-{start.month:02d}"
        if self.is_browser:
            return self._run_imported("monthly", key, (start, end), lambda: imported.load_monthly(
                self.cfg.yclients.import_dir, key, self.companies))
        return self._run("monthly", key, (start, end), lambda: self._compute_monthly(key), refresh)

    def _compute_monthly(self, month: str) -> dict:
        s = self.cfg.reports
        m_start, o_end = _month_bounds(month)
        o_start = _shift_month(m_start, -(s.other_window_months - 1))
        r_start = _shift_month(m_start, -(s.return_window_months - 1))
        h_start = _shift_month(m_start, -s.history_months)

        all_hist: list[Booking] = []
        for cid in self.companies:
            all_hist += self._bookings(cid, h_start, o_end)
        new_by_master = m.new_clients_by_master(all_hist, o_start, o_end, s.new_client_scope)

        rows, incomplete = [], []
        for cid, loc in self.companies.items():
            for sid, name in self._staff(cid).items():
                mine = [b for b in all_hist if b.company_id == cid and b.staff_id == sid]
                period = m.in_range(mine, o_start, o_end)
                working = self._working(cid, sid, o_start, o_end)
                if not period and not working:
                    continue  # not active in this period
                fr = m.fill_rate(period, working, s)
                if fr is None:
                    incomplete.append(f"{name}: нет графика работы, заполняемость не посчитана")
                rows.append({
                    "location": loc, "master": name, "staff_id": sid,
                    "return_rate": m.return_rate(m.in_range(mine, r_start, o_end)),
                    "fill_rate": fr,
                    "average_check": m.average_check(period),
                    "new_clients": new_by_master.get(sid, 0),
                    "addons": m.addon_services(period),
                    "visits": len(m.visits(period)),
                })
        if not rows:
            raise ReportUnavailable("no bookings or schedules came back for this period; check the YCLIENTS access rights")
        best = {}
        for k in ("return_rate", "fill_rate", "average_check", "new_clients", "addons"):
            vals = [r[k] for r in rows if r[k] is not None]
            if vals:
                top = max(vals)
                best[k] = [r["master"] for r in rows if r[k] == top]
        return {
            "month": month,
            "periods": {"return_rate": [r_start.isoformat(), o_end.isoformat()],
                        "other": [o_start.isoformat(), o_end.isoformat()]},
            "definitions": {"new_client_scope": s.new_client_scope,
                            "fill_rate_counts_no_shows": s.fill_rate_counts_no_shows},
            "masters": rows, "best": best, "incomplete": incomplete,
        }

    def _month_rows(self, p: dict) -> tuple[str, list[list]]:
        return MONTH_TAB, [[text(p["month"]), text(r["location"]), text(r["master"]), r["return_rate"],
                            r["fill_rate"], r["average_check"], r["new_clients"], r["addons"]]
                           for r in p["masters"]]

    # ------------------------------------------------------------------ weekly (Y7, Y10)
    def weekly(self, week_start: str | None = None, refresh: bool = False) -> dict:
        try:
            if week_start in (None, ""):
                t = self.cfg.today()
                ws = t - timedelta(days=t.weekday()) - timedelta(days=7)  # last full week
            else:
                d = _day(week_start, self.cfg.today())
                ws = d - timedelta(days=d.weekday())
        except BadRequest as e:
            return self._unavailable("weekly", str(week_start), str(e), bad_request=True)
        if self.is_browser:
            return self._run_imported("weekly", ws.isoformat(), (ws, ws + timedelta(days=6)),
                                      lambda: imported.load_weekly(self.cfg.yclients.import_dir, ws, self.companies))
        return self._run("weekly", ws.isoformat(), (ws, ws + timedelta(days=6)),
                         lambda: self._compute_weekly(ws), refresh)

    def _week_block(self, ws: date, hist: list[Booking]) -> dict[tuple[int, int], dict]:
        s = self.cfg.reports
        we = ws + timedelta(days=6)
        new_by_master = m.new_clients_by_master(hist, ws, we, s.new_client_scope)
        out = {}
        for cid in self.companies:
            for sid in self._staff(cid):
                mine = [b for b in hist if b.company_id == cid and b.staff_id == sid]
                period = m.in_range(mine, ws, we)
                created = [b for b in m.live(mine) if ws <= b.created.date() <= we]
                ch = m.channel_split(created)
                working = self._working(cid, sid, ws, we)
                if not period and not working:
                    continue
                out[(cid, sid)] = {
                    "fill_rate": m.fill_rate(period, working, s),
                    "visits": len(m.visits(period)),
                    "new_clients": new_by_master.get(sid, 0),
                    "no_shows": m.no_shows(period),
                    "bookings_online": ch["online"], "bookings_staff": ch["staff"],
                    "booked_min": m.booked_minutes(period, s), "working_min": working,
                }
        return out

    @staticmethod
    def _location_totals(rows: list[dict]) -> dict:
        tot = {k: sum(r.get(k, 0) for r in rows) for k in
               ("visits", "new_clients", "no_shows", "bookings_online", "bookings_staff")}
        working = sum(r.get("working_min", 0) for r in rows)
        tot["fill_rate"] = round(100.0 * sum(r.get("booked_min", 0) for r in rows) / working, 1) if working else None
        return tot

    def _compute_weekly(self, ws: date) -> dict:
        s = self.cfg.reports
        prev = ws - timedelta(days=7)
        h_start = _shift_month(ws.replace(day=1), -s.history_months)
        hist: list[Booking] = []
        for cid in self.companies:
            # +90 days so bookings created during the week for later dates are counted
            hist += self._bookings(cid, h_start, ws + timedelta(days=6 + 90))
        cur, before = self._week_block(ws, hist), self._week_block(prev, hist)
        if not cur:
            raise ReportUnavailable("no bookings or schedules came back for this week; check the YCLIENTS access rights")
        rows = []
        for (cid, sid), vals in cur.items():
            rows.append({"location": self.companies[cid], "master": self._staff(cid)[sid], **vals,
                         "previous_week": before.get((cid, sid), {})})
        totals = {}
        for loc in self.companies.values():
            mine = [r for r in rows if r["location"] == loc]
            totals[loc] = self._location_totals(mine)
            totals[loc]["previous_week"] = self._location_totals([r["previous_week"] for r in mine])
        return {"week_start": ws.isoformat(), "week_end": (ws + timedelta(days=6)).isoformat(),
                "masters": rows, "locations": totals}

    def _week_rows(self, p: dict) -> tuple[str, list[list]]:
        if p.get("data_source") == imported.DATA_SOURCE:   # one row per location: this mode has no per-master split
            return WEEK_TAB, [[date.fromisoformat(p["week_start"]), text(loc), text("все мастера"), v["fill_rate"],
                               v["visits"], v["new_clients"], v["no_shows"], None, None]
                              for loc, v in p["locations"].items()]
        return WEEK_TAB, [[date.fromisoformat(p["week_start"]), text(r["location"]), text(r["master"]),
                           r["fill_rate"], r["visits"], r["new_clients"], r["no_shows"], r["bookings_online"],
                           r["bookings_staff"]] for r in p["masters"]]

    # ------------------------------------------------------------------ daily (Y8, Y9, Y10)
    def day_load(self, day: str | None = None, refresh: bool = False) -> dict:
        try:
            d = _day(day, self.cfg.today())
        except BadRequest as e:
            return self._unavailable("day_load", str(day), str(e), bad_request=True)
        if self.is_browser:
            return self._not_supported("day_load", d.isoformat())
        return self._run("day_load", d.isoformat(), (d, d), lambda: self._compute_load(d), refresh)

    def _compute_load(self, d: date) -> dict:
        locs, any_staff = [], False
        for cid, loc in self.companies.items():
            masters, booked_t, work_t = [], 0, 0
            bs = self._bookings(cid, d, d)
            staff = self._staff(cid)
            any_staff = any_staff or bool(staff)
            for sid, name in staff.items():
                working = self._working(cid, sid, d, d)
                if not working:
                    continue
                booked = sum(b.length_min for b in m.live(bs) if b.staff_id == sid)
                booked_t += booked
                work_t += working
                masters.append({"master": name, "load_pct": round(100 * booked / working),
                                "booked_min": booked, "working_min": working})
            locs.append({"location": loc, "load_pct": round(100 * booked_t / work_t) if work_t else None,
                         "masters": masters})
        if not any_staff:
            raise ReportUnavailable("YCLIENTS returned no staff for any location; check the access rights")
        return {"day": d.isoformat(), "locations": locs}

    def day_bookings(self, day: str | None = None, refresh: bool = False) -> dict:
        try:
            d = _day(day, self.cfg.today())
        except BadRequest as e:
            return self._unavailable("day_bookings", str(day), str(e), bad_request=True)
        if self.is_browser:
            return self._not_supported("day_bookings", d.isoformat())
        return self._run("day_bookings", d.isoformat(), (d, d), lambda: self._compute_bookings(d), refresh)

    def _compute_bookings(self, d: date) -> dict:
        load_by_loc = {x["location"]: x["load_pct"] for x in self._compute_load(d)["locations"]}
        locs = []
        for cid, loc in self.companies.items():
            bs = m.live(self._bookings(cid, d, d + timedelta(days=90)))
            created_today = [b for b in bs if b.created.date() == d]
            staff = self._staff(cid)
            ns: dict[str, int] = {}
            for b in bs:
                if b.day == d and b.attendance == NO_SHOW:
                    name = staff.get(b.staff_id, str(b.staff_id))
                    ns[name] = ns.get(name, 0) + 1
            locs.append({"location": loc, "load_pct": load_by_loc.get(loc), "new_bookings": len(created_today),
                         **m.channel_split(created_today), "no_shows": sum(ns.values()), "no_shows_by_master": ns})
        return {"day": d.isoformat(), "locations": locs}

    def _day_rows(self, p: dict) -> tuple[str, list[list]]:
        return DAY_TAB, [[date.fromisoformat(p["day"]), text(x["location"]), x["load_pct"], x["new_bookings"],
                          x["online"], x["staff"], x["same_day"], x["in_advance"], x["no_shows"]]
                         for x in p["locations"]]


# ---------------------------------------------------------------------- formatting

def _num(x: float, decimals: int = 2) -> str:
    return f"{x:,.{decimals}f}".replace(",", " ")


def _pct(x: float | None) -> str:
    if x is None:
        return "нет данных"
    return f"{x:g}%" if isinstance(x, float) else f"{x}%"


def format_monthly(p: dict) -> str:
    """the owner's own layout: period line, then one block per master, 👍 on the best value."""
    if not p.get("available"):
        if p.get("not_collected"):
            return "Месячный отчёт ещё не собран. Пришлю, как только он будет готов. Цифр пока не показываю."
        return "Месячный отчёт сейчас недоступен: данные YCLIENTS получить не удалось. Цифр не показываю."
    if p.get("data_source") == imported.DATA_SOURCE:
        return _format_monthly_browser(p)
    rs, re_ = (date.fromisoformat(x) for x in p["periods"]["return_rate"])
    os_, oe = (date.fromisoformat(x) for x in p["periods"]["other"])
    f = lambda d: f"{d.day}.{d.month:02d}"  # noqa: E731
    lines = []
    if p.get("data_source") == "mock":
        lines += [f"⚠ {MOCK_BANNER}", ""]
    lines += [f"Возвращаемость с {f(rs)} по {f(re_)}. Остальные цифры с {f(os_)} по {f(oe)}", ""]
    if not p.get("period_closed", True):
        lines += [f"Месяц ещё не закончился: цифры на {p.get('as_of', '')}", ""]
    best = p.get("best", {})
    thumb = lambda k, r: " 👍" if r["master"] in best.get(k, []) else ""  # noqa: E731
    for r in p["masters"]:
        lines += [
            "",
            f"{r['master']}:",
            f"Возвращаемость {_pct(r['return_rate'])}{thumb('return_rate', r)}",
            f"Заполняемость {_pct(r['fill_rate'])}{thumb('fill_rate', r)}",
            "Средний чек " + (f"{_num(r['average_check'])} ₽" if r["average_check"] is not None else "нет данных")
            + thumb("average_check", r),
            f"•Новые клиенты {r['new_clients']}{thumb('new_clients', r)}",
            f"•Допуслуги {r['addons']}{thumb('addons', r)}",
        ]
    if p.get("incomplete"):
        lines += ["", "Неполные данные: " + "; ".join(p["incomplete"])]
    return "\n".join(lines).strip()


def _format_monthly_browser(p: dict) -> str:
    """The same per-master block, filled with YCLIENTS' own figures (browser mode)."""
    y, mo = p["month"].split("-")
    lines = [f"Отчёт по мастерам за {imported.MONTHS_RU[int(mo) - 1]} {y}. Цифры YCLIENTS; "
             "возвращаемость считается от базы клиентов за 60 дней."]
    best = p.get("best", {})
    thumb = lambda k, r: " 👍" if r["master"] in best.get(k, []) else ""  # noqa: E731
    money = lambda x: _num(x, 0 if float(x).is_integer() else 2)  # noqa: E731
    many = len(p.get("locations", {})) > 1
    for loc, info in p.get("locations", {}).items():
        if many:
            lines += ["", f"{loc}"]
        for r in (r for r in p["masters"] if r["location"] == loc):
            came_back = ""
            if r.get("returned") is not None and r.get("return_base") is not None:
                came_back = f" ({r['returned']} из {r['return_base']})"
            new = f"{r['new_clients']}"
            if r.get("clients") is not None:
                new += f" из {r['clients']}"
            lines += [
                "",
                f"{r['master']}:",
                f"Возвращаемость {_pct(r['return_rate'])}{came_back}{thumb('return_rate', r)}",
                f"Заполняемость {_pct(r['fill_rate'])}{thumb('fill_rate', r)}",
                "Средний чек " + (f"{money(r['average_check'])} ₽" if r["average_check"] is not None else "нет данных")
                + thumb("average_check", r),
                f"•Новые клиенты {new}{thumb('new_clients', r)}",
                f"•Допуслуги {r['addons']}{thumb('addons', r)}",
            ]
        notes = []
        if info.get("fill_rate") is not None:
            notes.append(f"Заполняемость по точке в целом {_pct(info['fill_rate'])} "
                         "(среднее YCLIENTS, оно ниже, чем у каждого мастера)")
        if info.get("skipped"):
            notes.append("Не вошли (нет визитов или не мастера): " + ", ".join(info["skipped"]))
        if notes:
            lines += [""] + notes
    if p.get("incomplete"):
        lines += ["", "Неполные данные: " + "; ".join(p["incomplete"])]
    return "\n".join(lines).strip()


_MONTHS_GEN = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
               "сентября", "октября", "ноября", "декабря")


def _span(start: date, end: date) -> str:
    if start.month == end.month:
        return f"{start.day}–{end.day} {_MONTHS_GEN[end.month - 1]}"
    return f"{start.day} {_MONTHS_GEN[start.month - 1]} – {end.day} {_MONTHS_GEN[end.month - 1]}"


def _delta(cur, prev, *, good_up: bool = True, unit: str = "") -> str:
    """Change against the week before, already worked out, so the model never does the arithmetic."""
    if cur is None or prev is None:
        return ""
    d = round(cur - prev, 1)
    if d == 0:
        return " (без изменений)"
    mark = "🟢" if (d > 0) == good_up else "🔴"
    size = _num(abs(d), 0 if float(d).is_integer() else 1)      # "70 000", "3.5"; never 7e+04
    return f" {mark} {'+' if d > 0 else '−'}{size}{unit}"


def format_weekly(p: dict) -> str:
    """Browser mode: one ready block per branch for a finished week, in the layout the operator approved.

    Rises in no-shows and cancellations are marked red, rises in everything else green.
    """
    if not p.get("available"):
        if p.get("not_collected"):
            return "Сводка за неделю ещё не собрана. Пришлю, как только она будет готова. Цифр пока не показываю."
        return "Сводка за неделю сейчас недоступна: данные YCLIENTS получить не удалось. Цифр не показываю."
    start, end = date.fromisoformat(p["week_start"]), date.fromisoformat(p["week_end"])
    money = lambda x: _num(x, 0 if float(x).is_integer() else 2)  # noqa: E731
    blocks = []
    for loc, v in p["locations"].items():
        pv = v.get("previous_week") or {}
        lines = [
            f"Сводка за неделю · {loc} · {_span(start, end)}",
            f"Заполняемость {_pct(v['fill_rate'])}{_delta(v['fill_rate'], pv.get('fill_rate'), unit=' п.п.')}",
            f"Визитов {v['visits']}{_delta(v['visits'], pv.get('visits'))}",
            f"Новых клиентов {v['new_clients']}{_delta(v['new_clients'], pv.get('new_clients'))}",
        ]
        missed = f"Клиентов не пришло {v['no_shows']}{_delta(v['no_shows'], pv.get('no_shows'), good_up=False)}"
        by_master = v.get("no_shows_by_master") or {}
        if by_master:
            missed += ": " + ", ".join(f"{m} ×{n}" for m, n in sorted(by_master.items(), key=lambda kv: (-kv[1], kv[0])))
        lines.append(missed)
        if "cancelled" in v:
            lines.append(f"Отмен {v['cancelled']}{_delta(v['cancelled'], pv.get('cancelled'), good_up=False)}")
        if "bookings" in v:
            lines.append(f"Записей {v['bookings']}{_delta(v['bookings'], pv.get('bookings'))}")
        if v.get("average_check") is not None:
            lines.append(f"Средний чек {money(v['average_check'])} ₽"
                         f"{_delta(v['average_check'], pv.get('average_check'))}")
        if not pv:
            lines.append("Сравнения с прошлой неделей нет: это первая собранная неделя.")
        blocks.append("\n".join(lines))
    if p.get("incomplete"):
        blocks.append("Неполные данные: " + "; ".join(p["incomplete"]))
    return "\n\n".join(blocks)
