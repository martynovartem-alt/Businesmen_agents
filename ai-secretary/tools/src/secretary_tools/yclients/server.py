"""MCP server `booking_reports`: read-only YCLIENTS reports (Y1-Y13).

The model can only call these fixed report functions. Each returns totals per
location and master; client identities never leave the tool.

Every result has `available`. When it is false there are no numbers in it and
the assistant must show none. `data_source: "mock"` means test data: the
assistant must say so. `period_closed: false` means the period is still running
and the numbers are live as of `as_of`.

The tools take no "refresh" switch on purpose: whether a report is frozen or
live depends only on whether its period has ended (see reports.py).
"""
from __future__ import annotations

import logging

from mcp.server.fastmcp import FastMCP

from ..config import load_config
from ..sheets import open_workbook
from .feed import DailyFeed
from .reports import ReportEngine, format_monthly, format_weekly
from .source import make_source

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s reports %(message)s")
mcp = FastMCP("booking_reports")
_engine: ReportEngine | None = None
_feed: DailyFeed | None = None


def engine() -> ReportEngine:
    global _engine
    if _engine is None:
        cfg = load_config()
        y = cfg.yclients
        # neither call touches the network or raises: problems surface per report as available=false
        wb = open_workbook(cfg.sheet_id, cfg.google_key_path) if cfg.sheet_id else None
        _engine = ReportEngine(cfg, make_source(y.mode, y.base_url, y.timeout_s, y.page_size), wb)
    return _engine


@mcp.tool()
def monthly_report(month: str | None = None) -> dict:
    """Monthly report per master (return rate, fill rate, average check, new clients, add-ons).

    In feed mode the report is per branch, added up from the daily results, with no per-master split.
    month = 'YYYY-MM' (default: last month). `text` is ready to send in the owner's layout;
    send it as is, including any test-data or "month not finished" line it carries.
    """
    e = engine()
    if e.cfg.yclients.mode == "feed":
        return feed().month(month)      # per branch, added up from the daily results; no per-master split
    p = e.monthly(month)
    p["text"] = format_monthly(p)
    return p


@mcp.tool()
def weekly_report(week_start: str | None = None) -> dict:
    """Weekly digest per location and master vs the previous week: fill rate, visits,
    new clients, no-shows, bookings by channel. Default: last full Mon..Sun week.

    When the result has `text` (browser mode: YCLIENTS' own figures per location, collected
    after the week ends), send `text` as is: the changes against the week before are already in it.
    """
    e = engine()
    if e.cfg.yclients.mode == "feed":
        return feed().week(week_start)
    p = e.weekly(week_start)
    if e.is_browser:
        p["text"] = format_weekly(p)
    return p


@mcp.tool()
def today_load(day: str | None = None) -> dict:
    """Load per location and master for a day (default today): booked time against working time, percent.

    `not_supported: true` means this number is not collected in the current mode: follow `instruction`.
    """
    e = engine()
    if e.cfg.yclients.mode == "feed":
        return e._not_supported("day_load", str(day or ""))
    return e.day_load(day)


@mcp.tool()
def bookings_today(day: str | None = None) -> dict:
    """Bookings created on a day (default today) by channel (online / staff) and lead time
    (same day / in advance), plus no-shows per master for that day.

    `not_supported: true` means this number is not collected in the current mode: follow `instruction`.
    """
    e = engine()
    if e.cfg.yclients.mode == "feed":
        return e._not_supported("day_bookings", str(day or ""))
    return e.day_bookings(day)


def feed() -> DailyFeed:
    global _feed
    if _feed is None:
        e = engine()
        other = e.cfg.reports_sheet_id
        wb = open_workbook(other, e.cfg.google_key_path) if other else e.wb
        _feed = DailyFeed(e.cfg, wb, other or e.cfg.sheet_id)
    return _feed


@mcp.tool()
def save_daily_report(text: str) -> dict:
    """Store a daily result from the franchise's YCLIENTS bot: a message with a branch name, the line
    "Результат работы за ДД.ММ.ГГГГ:" and lines such as "Общий доход: ...", "Всего записей: ...".

    Pass the whole message text unchanged. It is read by fixed rules here, so do not summarise, fix or
    retype it. If `ok` is false nothing was stored: follow `instruction`. If `ok` is true reply with `text`.
    """
    return feed().save(text)


@mcp.tool()
def daily_result(day: str | None = None) -> dict:
    """The stored daily results of all branches for one day, combined (default: yesterday). day = 'YYYY-MM-DD'.
    `text` is ready to send as is: totals, one line per branch, and "(!) Нет отчёта из ..." for every
    branch whose result has not arrived. When `available` is false, send `text` and no numbers."""
    return feed().day(day)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
