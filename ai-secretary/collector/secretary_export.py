"""Writes the two files of totals the AI secretary reads in browser mode (YCLIENTS_MODE=browser).

Copy this one file next to your own YCLIENTS collector (the program that reads YCLIENTS'
report screens in a browser) and call it at the end of a weekly and a monthly run:

    from secretary_export import write_weekly, write_monthly

    write_weekly("out", "2026-01-05", [{
        "company_id": 123456,
        "current":  {"fill_rate": 48.5, "visits": 74, "new_clients": 12, "no_shows": 3},
        "previous": {"fill_rate": 45.0, "visits": 70, "new_clients": 15, "no_shows": 2},   # or None
        "no_shows_by_master": {"Алексей": 2, "Мария": 1},
    }])

    write_monthly("out", "2026-01", [{
        "company_id": 123456, "salon_fill_rate": 41.0, "skipped": ["Администратор"],
        "masters": [{"master": "Алексей", "fill_rate": 55.5, "average_check": 1900, "visits": 120,
                     "return_rate": 34, "returned": 25, "return_base": 74,
                     "new_clients": 30, "clients": 110, "addons": 12}],
    }])

Then copy the file into the secretary's import folder (docs/YCLIENTS_BROWSER.md says how).

What this module guarantees:
  - Only the keys listed below are written. Anything else in your dictionaries, revenue and
    other money totals included, is left out; the names of the keys left out are returned.
  - A missing required key stops the export with an error that names the key, never a value.
  - The file appears under its final name only when it is complete (written aside, then renamed).

Standard library only; Python 3.9 or newer. The secretary checks every file again when it reads it.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path

SCHEMA_VERSION = 1

WEEK_REQUIRED = ("fill_rate", "visits", "new_clients", "no_shows")
WEEK_OPTIONAL = ("cancelled", "bookings", "average_check")
MASTER_REQUIRED = ("master", "fill_rate", "average_check", "visits", "return_rate", "new_clients", "addons")
MASTER_OPTIONAL = ("returned", "return_base", "clients")


def _pick(src: dict, where: str, required: tuple, optional: tuple, left_out: set) -> dict:
    if not isinstance(src, dict):
        raise ValueError(f"{where} is not a dictionary")
    for k in required:
        if k not in src:
            raise ValueError(f"{where} misses {k!r}")
    left_out.update(str(k)[:30] for k in src if k not in required and k not in optional)
    return {k: src[k] for k in required + optional if k in src}


def _stamp(collected_at) -> str:
    if collected_at is None:
        collected_at = datetime.now()
    if isinstance(collected_at, datetime):
        return collected_at.strftime("%Y-%m-%d %H:%M")
    return str(collected_at)


def _write(out_dir, name: str, payload: dict) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    final, tmp = out / name, out / f".{name}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, final)
    return final


def write_weekly(out_dir, week_start, branches: list, collected_at=None) -> tuple[Path, list[str]]:
    """One finished Monday..Sunday week. Returns (file path, names of the keys that were left out)."""
    ws = week_start if isinstance(week_start, date) else date.fromisoformat(str(week_start))
    if ws.weekday() != 0:
        raise ValueError("week_start must be a Monday")
    left_out: set = set()
    rows = []
    for i, b in enumerate(branches):
        where = f"branches[{i}]"
        if "company_id" not in b or "current" not in b:
            raise ValueError(f"{where} needs 'company_id' and 'current'")
        row = {"company_id": int(b["company_id"]),
               "current": _pick(b["current"], f"{where}.current", WEEK_REQUIRED, WEEK_OPTIONAL, left_out),
               "previous": (None if b.get("previous") is None else
                            _pick(b["previous"], f"{where}.previous", WEEK_REQUIRED, WEEK_OPTIONAL, left_out))}
        by_master = b.get("no_shows_by_master")
        if by_master:
            row["no_shows_by_master"] = {str(k): int(v) for k, v in by_master.items()}
        left_out.update(str(k)[:30] for k in b if k not in ("company_id", "current", "previous", "no_shows_by_master"))
        rows.append(row)
    if not rows:
        raise ValueError("no branches to write")
    payload = {"schema": SCHEMA_VERSION, "kind": "weekly", "week_start": ws.isoformat(),
               "collected_at": _stamp(collected_at), "branches": rows}
    return _write(out_dir, f"weekly-{ws.isoformat()}.json", payload), sorted(left_out)


def write_monthly(out_dir, month: str, branches: list, collected_at=None) -> tuple[Path, list[str]]:
    """One finished month ('YYYY-MM') per master. Returns (file path, names of the keys that were left out)."""
    datetime.strptime(month, "%Y-%m")
    left_out: set = set()
    rows = []
    for i, b in enumerate(branches):
        where = f"branches[{i}]"
        if "company_id" not in b or not b.get("masters"):
            raise ValueError(f"{where} needs 'company_id' and at least one master")
        row = {"company_id": int(b["company_id"]),
               "masters": [_pick(m, f"{where}.masters[{j}]", MASTER_REQUIRED, MASTER_OPTIONAL, left_out)
                           for j, m in enumerate(b["masters"])]}
        if b.get("salon_fill_rate") is not None:
            row["salon_fill_rate"] = b["salon_fill_rate"]
        if b.get("skipped"):
            row["skipped"] = [str(s) for s in b["skipped"]]
        left_out.update(str(k)[:30] for k in b if k not in ("company_id", "masters", "salon_fill_rate", "skipped"))
        rows.append(row)
    if not rows:
        raise ValueError("no branches to write")
    payload = {"schema": SCHEMA_VERSION, "kind": "monthly", "month": month,
               "collected_at": _stamp(collected_at), "branches": rows}
    return _write(out_dir, f"monthly-{month}.json", payload), sorted(left_out)
