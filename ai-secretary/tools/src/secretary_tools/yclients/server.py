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
from .reports import ReportEngine, format_monthly
from .source import make_source

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s reports %(message)s")
mcp = FastMCP("booking_reports")
_engine: ReportEngine | None = None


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

    month = 'YYYY-MM' (default: last month). `text` is ready to send in the owner's layout;
    send it as is, including any test-data or "month not finished" line it carries.
    """
    p = engine().monthly(month)
    p["text"] = format_monthly(p)
    return p


@mcp.tool()
def weekly_report(week_start: str | None = None) -> dict:
    """Weekly digest per location and master vs the previous week: fill rate, visits,
    new clients, no-shows, bookings by channel. Default: last full Mon..Sun week."""
    return engine().weekly(week_start)


@mcp.tool()
def today_load(day: str | None = None) -> dict:
    """Load per location and master for a day (default today): booked time against working time, percent."""
    return engine().day_load(day)


@mcp.tool()
def bookings_today(day: str | None = None) -> dict:
    """Bookings created on a day (default today) by channel (online / staff) and lead time
    (same day / in advance), plus no-shows per master for that day."""
    return engine().day_bookings(day)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
