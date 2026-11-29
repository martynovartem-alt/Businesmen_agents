"""The collector-side writer (collector/secretary_export.py) produces files the secretary accepts."""
import importlib.util
from datetime import date
from pathlib import Path

import pytest

from secretary_tools.yclients import imported

_spec = importlib.util.spec_from_file_location(
    "secretary_export", Path(__file__).parents[2] / "collector" / "secretary_export.py")
export = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(export)

COMPANIES = {123456: "Точка 1"}
WEEK = {"fill_rate": 48.5, "visits": 74, "new_clients": 12, "no_shows": 3, "cancelled": 6}
MASTER = {"master": "Алексей", "fill_rate": 55.5, "average_check": 1900, "visits": 120, "return_rate": 34,
          "returned": 25, "return_base": 74, "new_clients": 30, "clients": 110, "addons": 12}


def test_weekly_round_trip_and_money_left_out(tmp_path):
    path, left_out = export.write_weekly(tmp_path, "2026-01-05", [{
        "company_id": 123456, "current": {**WEEK, "revenue": 140600}, "previous": None,
        "no_shows_by_master": {"Алексей": 2}}], collected_at="2026-01-12 01:04")
    assert path.name == "weekly-2026-01-05.json" and left_out == ["revenue"]
    assert "revenue" not in path.read_text(encoding="utf-8") and "140600" not in path.read_text(encoding="utf-8")
    p = imported.load_weekly(tmp_path, date(2026, 1, 5), COMPANIES)
    assert p["locations"]["Точка 1"]["visits"] == 74
    assert p["locations"]["Точка 1"]["no_shows_by_master"] == {"Алексей": 2}
    assert not list(tmp_path.glob(".*.tmp"))


def test_monthly_round_trip(tmp_path):
    path, left_out = export.write_monthly(tmp_path, "2026-01", [{
        "company_id": 123456, "salon_fill_rate": 41.0, "skipped": ["Администратор"],
        "masters": [{**MASTER, "addons_revenue": 6900}]}], collected_at="2026-02-01 01:24")
    assert left_out == ["addons_revenue"]
    p = imported.load_monthly(tmp_path, "2026-01", COMPANIES)
    assert p["masters"][0]["return_rate"] == 34 and p["locations"]["Точка 1"]["skipped"] == ["Администратор"]


def test_errors_name_the_key_not_a_value(tmp_path):
    with pytest.raises(ValueError, match="must be a Monday"):
        export.write_weekly(tmp_path, "2026-01-06", [{"company_id": 1, "current": WEEK}])
    broken = {k: v for k, v in WEEK.items() if k != "visits"}
    with pytest.raises(ValueError, match="misses 'visits'") as e:
        export.write_weekly(tmp_path, "2026-01-05", [{"company_id": 1, "current": broken}])
    assert "48.5" not in str(e.value)
    assert not list(tmp_path.iterdir())      # nothing half-written
