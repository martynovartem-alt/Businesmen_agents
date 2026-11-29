"""Totals collected outside the secretary and handed over as JSON files (YCLIENTS_MODE=browser).

While the YCLIENTS API is not available, a separate collector reads YCLIENTS' own
report screens in a browser and writes one small JSON file per finished week and
month into `yclients.import_dir`. This module is the only place those files are
read. docs/YCLIENTS_BROWSER.md describes the file format and who writes the files.

The rules are the same as for the API adapter:
  - Allow-list. A key this module does not know makes the whole file unusable.
    Money totals (revenue, salaries) are not on the list.
  - Fail closed. A missing or wrong-typed value is an error, never a default.
  - No client data. The only free text is a master's name; text that looks like
    a phone number, an e-mail address or a link is refused.
  - Errors name the file and the key, never a value.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

from .model import ReportUnavailable

SCHEMA_VERSION = 1
MAX_BYTES = 256 * 1024
DATA_SOURCE = "yclients_browser"
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")
_MONEY_WORDS = ("revenue", "income", "salary", "payroll", "cash", "выруч", "зарплат", "касс")
MONTHS_RU = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
             "сентябрь", "октябрь", "ноябрь", "декабрь")


class NotCollected(ReportUnavailable):
    """The file for this period has not arrived."""


class _Bad(ValueError):
    """The file does not look the way this module expects. Carries a key name, never a value."""


def weekly_path(import_dir: Path, week_start: date) -> Path:
    return Path(import_dir) / f"weekly-{week_start.isoformat()}.json"


def monthly_path(import_dir: Path, month: str) -> Path:
    return Path(import_dir) / f"monthly-{month}.json"


# ---------------------------------------------------------------------------- validation

def _obj(v, where: str, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict:
    if not isinstance(v, dict):
        raise _Bad(f"{where} is not an object")
    for k in v:
        if k not in required and k not in optional:
            shown = str(k)[:30]
            if any(w in shown.lower() for w in _MONEY_WORDS):
                raise _Bad(f"{where} carries {shown!r}: money totals are outside the secretary's scope, leave them out")
            raise _Bad(f"{where} has a key that is not accepted: {shown!r}")
    for k in required:
        if k not in v:
            raise _Bad(f"{where} misses {k!r}")
    return v


def _num(v, where: str, *, hi: float | None = None, whole: bool = False, nullable: bool = False,
         digits: int = 2):
    if v is None:
        if nullable:
            return None
        raise _Bad(f"{where} is empty")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise _Bad(f"{where} is not a number")
    if v < 0 or (hi is not None and v > hi):
        raise _Bad(f"{where} is out of range")
    if whole:
        if int(v) != v:
            raise _Bad(f"{where} is not a whole number")
        return int(v)
    return round(float(v), digits)


def _name(v, where: str) -> str:
    if not isinstance(v, str) or not v.strip():
        raise _Bad(f"{where} is not a name")
    v = " ".join(v.split())
    if len(v) > 60 or "@" in v or "://" in v or sum(c.isdigit() for c in v) >= 5:
        raise _Bad(f"{where} does not look like a staff name")
    return v


def _pct(v, where: str, nullable: bool = True):
    return _num(v, where, hi=300, nullable=nullable, digits=1)


def _read(path: Path, kind: str, key_field: str, key_value: str) -> dict:
    if not path.is_file():
        raise NotCollected(f"{path.name} has not arrived in the import folder")
    try:
        if path.stat().st_size > MAX_BYTES:
            raise _Bad("the file is larger than a report of totals can be")
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        if isinstance(e, _Bad):
            raise
        raise _Bad("the file cannot be read as JSON") from None
    top = _obj(raw, "the file", ("schema", "kind", key_field, "collected_at", "branches"))
    if top["schema"] != SCHEMA_VERSION:
        raise _Bad(f"'schema' must be {SCHEMA_VERSION}")
    if top["kind"] != kind:
        raise _Bad(f"'kind' must be {kind!r}")
    if top[key_field] != key_value:
        raise _Bad(f"{key_field!r} does not match the file name")
    if not isinstance(top["collected_at"], str) or not _STAMP.fullmatch(top["collected_at"]):
        raise _Bad("'collected_at' must look like YYYY-MM-DD HH:MM")
    if not isinstance(top["branches"], list) or not top["branches"]:
        raise _Bad("'branches' must be a list with at least one branch")
    return top


def _branch_name(b: dict, where: str, companies: dict[int, str], seen: set[int]) -> str:
    cid = b["company_id"]
    if isinstance(cid, bool) or not isinstance(cid, int):
        raise _Bad(f"{where}.company_id is not a whole number")
    if cid not in companies:
        raise _Bad(f"{where}.company_id is not one of yclients.companies in client.yaml")
    if cid in seen:
        raise _Bad(f"{where}.company_id appears twice")
    seen.add(cid)
    return companies[cid]


_WEEK_REQUIRED = ("fill_rate", "visits", "new_clients", "no_shows")
_WEEK_OPTIONAL = ("cancelled", "bookings", "average_check")


def _week_totals(v, where: str) -> dict:
    t = _obj(v, where, _WEEK_REQUIRED, _WEEK_OPTIONAL)
    out = {"fill_rate": _pct(t["fill_rate"], f"{where}.fill_rate")}
    for k in ("visits", "new_clients", "no_shows"):
        out[k] = _num(t[k], f"{where}.{k}", whole=True)
    for k in ("cancelled", "bookings"):
        if k in t:
            out[k] = _num(t[k], f"{where}.{k}", whole=True)
    if "average_check" in t:
        out["average_check"] = _num(t["average_check"], f"{where}.average_check", nullable=True)
    return out


# ---------------------------------------------------------------------------- loaders

def _wrap(path: Path, fn):
    try:
        return fn()
    except _Bad as e:
        raise ReportUnavailable(f"{path.name}: {e}") from None


def load_weekly(import_dir: Path, week_start: date, companies: dict[int, str]) -> dict:
    """One finished Mon..Sun week per branch, with the week before it for comparison."""
    path = weekly_path(import_dir, week_start)

    def build() -> dict:
        top = _read(path, "weekly", "week_start", week_start.isoformat())
        seen: set[int] = set()
        locations: dict[str, dict] = {}
        for i, raw in enumerate(top["branches"]):
            where = f"branches[{i}]"
            b = _obj(raw, where, ("company_id", "current", "previous"), ("no_shows_by_master",))
            loc = _branch_name(b, where, companies, seen)
            cur = _week_totals(b["current"], f"{where}.current")
            cur["previous_week"] = {} if b["previous"] is None else _week_totals(b["previous"], f"{where}.previous")
            by_master = b.get("no_shows_by_master") or {}
            if not isinstance(by_master, dict):
                raise _Bad(f"{where}.no_shows_by_master is not an object")
            cur["no_shows_by_master"] = {
                _name(k, f"{where}.no_shows_by_master key"): _num(n, f"{where}.no_shows_by_master value", whole=True)
                for k, n in by_master.items()}
            locations[loc] = cur
        missing = [name for cid, name in companies.items() if cid not in seen]
        return {"week_start": week_start.isoformat(),
                "week_end": (week_start + timedelta(days=6)).isoformat(),
                "collected_at": top["collected_at"], "masters": [], "locations": locations,
                "incomplete": [f"{name}: за эту неделю данных нет" for name in missing],
                "definitions": "YCLIENTS' own figures, read from its report screens; no per-master split and no "
                               "online/staff split in this mode"}

    return _wrap(path, build)


_MASTER_REQUIRED = ("master", "fill_rate", "average_check", "visits", "return_rate", "new_clients", "addons")
_MASTER_OPTIONAL = ("returned", "return_base", "clients")
BEST_KEYS = ("return_rate", "fill_rate", "average_check", "new_clients", "addons")


def best_of(rows: list[dict]) -> dict[str, list[str]]:
    best = {}
    for k in BEST_KEYS:
        vals = [r[k] for r in rows if r.get(k) is not None]
        if vals:
            top = max(vals)
            best[k] = [r["master"] for r in rows if r.get(k) == top]
    return best


def load_monthly(import_dir: Path, month: str, companies: dict[int, str]) -> dict:
    """One finished month per master, in YCLIENTS' own definitions."""
    path = monthly_path(import_dir, month)

    def build() -> dict:
        top = _read(path, "monthly", "month", month)
        seen: set[int] = set()
        rows: list[dict] = []
        locations: dict[str, dict] = {}
        for i, raw in enumerate(top["branches"]):
            where = f"branches[{i}]"
            b = _obj(raw, where, ("company_id", "masters"), ("salon_fill_rate", "skipped"))
            loc = _branch_name(b, where, companies, seen)
            if not isinstance(b["masters"], list) or not b["masters"]:
                raise _Bad(f"{where}.masters must be a list with at least one master")
            names: set[str] = set()
            for j, rm in enumerate(b["masters"]):
                w = f"{where}.masters[{j}]"
                r = _obj(rm, w, _MASTER_REQUIRED, _MASTER_OPTIONAL)
                name = _name(r["master"], f"{w}.master")
                if name in names:
                    raise _Bad(f"{w}.master appears twice in this branch")
                names.add(name)
                row = {"location": loc, "master": name,
                       "return_rate": _pct(r["return_rate"], f"{w}.return_rate"),
                       "fill_rate": _pct(r["fill_rate"], f"{w}.fill_rate"),
                       "average_check": _num(r["average_check"], f"{w}.average_check", nullable=True),
                       "new_clients": _num(r["new_clients"], f"{w}.new_clients", whole=True),
                       "addons": _num(r["addons"], f"{w}.addons", whole=True),
                       "visits": _num(r["visits"], f"{w}.visits", whole=True)}
                for k in _MASTER_OPTIONAL:
                    if k in r:
                        row[k] = _num(r[k], f"{w}.{k}", whole=True, nullable=True)
                rows.append(row)
            skipped = b.get("skipped") or []
            if not isinstance(skipped, list):
                raise _Bad(f"{where}.skipped is not a list")
            locations[loc] = {
                "fill_rate": _pct(b.get("salon_fill_rate"), f"{where}.salon_fill_rate"),
                "skipped": [_name(s, f"{where}.skipped item") for s in skipped]}
        missing = [name for cid, name in companies.items() if cid not in seen]
        return {"month": month, "collected_at": top["collected_at"], "periods": None,
                "masters": rows, "best": best_of(rows), "locations": locations,
                "incomplete": [f"{name}: за этот месяц данных нет" for name in missing],
                "definitions": "YCLIENTS' own figures per master; return rate = clients who came back out of "
                               "the 60-day base, as on the YCLIENTS retention report"}

    return _wrap(path, build)
