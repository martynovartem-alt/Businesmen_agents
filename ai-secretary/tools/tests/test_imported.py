"""Browser mode: weekly and monthly totals arrive as files from an outside collector."""
import json
import shutil
from datetime import date, datetime
from pathlib import Path

import pytest

from secretary_tools.sheets import MONTH_TAB, WEEK_TAB
from secretary_tools.yclients import imported
from secretary_tools.yclients.model import ReportUnavailable
from secretary_tools.yclients.reports import ReportEngine, format_monthly, format_weekly
from secretary_tools.yclients.source import make_source

EXAMPLES = Path(__file__).parents[2] / "config" / "yclients_import.example"
COMPANIES = {123456: "Точка 1"}


@pytest.fixture
def bcfg(cfg, tmp_path):
    cfg.yclients.mode = "browser"
    cfg.yclients.companies = dict(COMPANIES)
    cfg.yclients.import_dir = tmp_path / "yclients_import"
    cfg.yclients.import_dir.mkdir()
    cfg.set(2026, 2, 2, 9, 0)   # Monday after January
    return cfg


def engine(cfg, wb=None):
    return ReportEngine(cfg, make_source(cfg.yclients.mode), wb)


def drop(cfg, name):
    shutil.copy(EXAMPLES / name, cfg.yclients.import_dir / name)


def edit(cfg, name, change):
    path = cfg.yclients.import_dir / name
    data = json.loads((EXAMPLES / name).read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------------------------ happy path

def test_monthly_from_file_is_stored_mirrored_and_formatted(bcfg, wb):
    drop(bcfg, "monthly-2026-01.json")
    p = engine(bcfg, wb).monthly()            # default = last month
    assert p["available"] and p["data_source"] == "yclients_browser" and p["period_closed"]
    assert [r["master"] for r in p["masters"]] == ["Алексей (пример)", "Мария (пример)"]
    assert p["best"]["return_rate"] == ["Мария (пример)"] and p["best"]["fill_rate"] == ["Алексей (пример)"]
    assert len(wb.tabs[MONTH_TAB]) == 3       # header + one row per master
    text = format_monthly(p)
    assert "за январь 2026" in text and "Возвращаемость 34% (25 из 74)" in text
    assert "Новые клиенты 30 из 110" in text and "Средний чек 1 900 ₽" in text and "2 050.50 ₽" in text
    assert "Заполняемость по точке в целом 41%" in text and "Администратор (пример)" in text
    assert "ТЕСТОВЫЕ" not in text


def test_stored_report_survives_file_removal_and_is_not_appended_twice(bcfg, wb):
    drop(bcfg, "monthly-2026-01.json")
    e = engine(bcfg, wb)
    first = e.monthly("2026-01")
    (bcfg.yclients.import_dir / "monthly-2026-01.json").unlink()
    again = engine(bcfg, wb).monthly("2026-01")
    assert again["from_store"] and again["masters"] == first["masters"]
    assert len(wb.tabs[MONTH_TAB]) == 3


def test_recollected_file_replaces_stored_numbers_but_sheet_keeps_one_copy(bcfg, wb):
    drop(bcfg, "monthly-2026-01.json")
    e = engine(bcfg, wb)
    e.monthly("2026-01")

    def newer(d):
        d["collected_at"] = "2026-02-02 08:00"
        d["branches"][0]["masters"][0]["visits"] = 121
    edit(bcfg, "monthly-2026-01.json", newer)
    p = e.monthly("2026-01")
    assert p["masters"][0]["visits"] == 121 and "from_store" not in p
    assert len(wb.tabs[MONTH_TAB]) == 3


def test_weekly_from_file(bcfg, wb):
    bcfg.set(2026, 1, 12, 9, 0)               # Monday: last full week starts 2026-01-05
    drop(bcfg, "weekly-2026-01-05.json")
    p = engine(bcfg, wb).weekly()
    loc = p["locations"]["Точка 1"]
    assert p["available"] and p["week_end"] == "2026-01-11" and p["masters"] == []
    assert loc["fill_rate"] == 48.5 and loc["previous_week"]["visits"] == 70
    assert loc["no_shows_by_master"] == {"Алексей (пример)": 2, "Мария (пример)": 1}
    assert wb.tabs[WEEK_TAB][1][1:5] == ["Точка 1", "все мастера", 48.5, 74]


def test_first_week_may_have_no_previous(bcfg):
    bcfg.set(2026, 1, 12, 9, 0)
    edit(bcfg, "weekly-2026-01-05.json", lambda d: d["branches"][0].update(previous=None))
    assert engine(bcfg).weekly()["locations"]["Точка 1"]["previous_week"] == {}


# ------------------------------------------------------------------ what does not exist in this mode

def test_today_numbers_are_not_supported_and_carry_no_numbers(bcfg):
    e = engine(bcfg)
    for p in (e.day_load(), e.day_bookings()):
        assert p["available"] is False and p["not_supported"] is True
        assert "Leave this block out" in p["instruction"] and "locations" not in p


def test_missing_file_is_not_collected(bcfg):
    p = engine(bcfg).monthly("2026-01")
    assert p["available"] is False and p["not_collected"] is True and "masters" not in p
    assert "ещё не собран" in format_monthly(p)


def test_running_period_is_refused_even_if_a_file_exists(bcfg):
    bcfg.set(2026, 1, 20, 9, 0)
    drop(bcfg, "monthly-2026-01.json")
    p = engine(bcfg).monthly("2026-01")
    assert p["available"] is False and p["not_collected"] is True


def test_report_left_by_mock_mode_is_not_served(bcfg, wb):
    bcfg.yclients.mode = "mock"
    bcfg.yclients.companies = {}        # mock mode has its own made-up branches
    assert engine(bcfg, wb).monthly("2026-01")["data_source"] == "mock"
    bcfg.yclients.mode = "browser"
    bcfg.yclients.companies = dict(COMPANIES)
    assert engine(bcfg, wb).monthly("2026-01")["available"] is False
    drop(bcfg, "monthly-2026-01.json")
    assert engine(bcfg, wb).monthly("2026-01")["data_source"] == "yclients_browser"


# ------------------------------------------------------------------ fail closed

def bad_month(change):
    def run(cfg):
        edit(cfg, "monthly-2026-01.json", change)
        return engine(cfg).monthly("2026-01")
    return run


@pytest.mark.parametrize("change, expect", [
    (lambda d: d["branches"][0]["masters"][0].update(revenue=250000), "money totals"),
    (lambda d: d["branches"][0]["masters"][0].update(phone="x"), "not accepted"),
    (lambda d: d["branches"][0]["masters"][0].pop("visits"), "misses 'visits'"),
    (lambda d: d["branches"][0]["masters"][0].update(visits="96"), "not a number"),
    (lambda d: d["branches"][0]["masters"][0].update(visits=True), "not a number"),
    (lambda d: d["branches"][0]["masters"][0].update(visits=-1), "out of range"),
    (lambda d: d["branches"][0]["masters"][0].update(visits=9.5), "whole number"),
    (lambda d: d["branches"][0]["masters"][0].update(master="Иван +7 921 123-45-67"), "staff name"),
    (lambda d: d["branches"][0]["masters"][0].update(master="ivan@example.com"), "staff name"),
    (lambda d: d["branches"][0]["masters"][1].update(master="Алексей (пример)"), "appears twice"),
    (lambda d: d["branches"][0].update(company_id=999), "client.yaml"),
    (lambda d: d.update(schema=2), "'schema'"),
    (lambda d: d.update(month="2026-02"), "does not match the file name"),
    (lambda d: d.update(collected_at="вчера"), "collected_at"),
    (lambda d: d.update(branches=[]), "at least one branch"),
])
def test_bad_files_give_no_numbers(bcfg, change, expect):
    p = bad_month(change)(bcfg)
    assert p["available"] is False and "masters" not in p and expect in p["reason"]


def test_error_text_never_repeats_a_value(bcfg):
    secret = "Пётр Петров 89211234567"
    p = bad_month(lambda d: d["branches"][0]["masters"][0].update(master=secret))(bcfg)
    assert secret not in json.dumps(p, ensure_ascii=False)


def test_not_json_and_oversized(bcfg):
    path = bcfg.yclients.import_dir / "monthly-2026-01.json"
    path.write_text("<html>blocked</html>", encoding="utf-8")
    assert "cannot be read as JSON" in engine(bcfg).monthly("2026-01")["reason"]
    path.write_text(" " * (imported.MAX_BYTES + 1), encoding="utf-8")
    assert "larger" in engine(bcfg).monthly("2026-01")["reason"]


def test_branch_missing_from_file_is_named(bcfg):
    bcfg.yclients.companies[234567] = "Точка 2"
    drop(bcfg, "monthly-2026-01.json")
    p = engine(bcfg).monthly("2026-01")
    assert p["available"] and p["incomplete"] == ["Точка 2: за этот месяц данных нет"]
    assert "Неполные данные: Точка 2" in format_monthly(p)


def test_loader_is_the_only_reader_and_examples_are_valid():
    w = imported.load_weekly(EXAMPLES, date(2026, 1, 5), COMPANIES)
    m = imported.load_monthly(EXAMPLES, "2026-01", COMPANIES)
    assert w["locations"] and m["masters"]
    with pytest.raises(ReportUnavailable):
        imported.load_monthly(EXAMPLES, "2026-03", COMPANIES)


def test_unknown_mode_still_blocked():
    with pytest.raises(ReportUnavailable):
        make_source("browsr").staff(1)


# ------------------------------------------------------------------ weekly text

def test_weekly_text_has_changes_worked_out(bcfg):
    drop(bcfg, "weekly-2026-01-05.json")
    text = format_weekly(engine(bcfg).weekly("2026-01-05"))
    assert text.splitlines()[0] == "Сводка за неделю · Точка 1 · 5–11 января"
    assert "Заполняемость 48.5% 🟢 +3.5 п.п." in text
    assert "Визитов 74 🟢 +4" in text
    assert "Новых клиентов 12 🔴 −3" in text
    assert "Клиентов не пришло 3 🔴 +1: Алексей (пример) ×2, Мария (пример) ×1" in text   # more no-shows is bad
    assert "Отмен 6 🔴 +2" in text
    assert "Средний чек 1 900 ₽ 🟢 +50" in text
    assert "выруч" not in text.lower()


def test_weekly_text_without_previous_week_and_when_missing(bcfg):
    edit(bcfg, "weekly-2026-01-05.json", lambda d: d["branches"][0].update(previous=None))
    text = format_weekly(engine(bcfg).weekly("2026-01-05"))
    assert "первая собранная неделя" in text and "🟢" not in text and "🔴" not in text
    missing = format_weekly(engine(bcfg).weekly("2026-01-12"))
    assert "ещё не собрана" in missing and not any(ch.isdigit() for ch in missing)
