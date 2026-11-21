"""Booking reports: Y1-Y12, acceptance checks 5, 6 (tool side), 10, and the failure cases found in review."""
import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from secretary_tools.config import ReportSettings
from secretary_tools.sheets import DAY_TAB, MONTH_TAB, WEEK_TAB, MemoryWorkbook, parse_date
from secretary_tools.yclients import metrics as m
from secretary_tools.yclients import source as source_mod
from secretary_tools.yclients.model import CAME, NO_SHOW, Booking, ReportUnavailable, Service
from secretary_tools.yclients.reports import MOCK_BANNER, ReportEngine, format_monthly
from secretary_tools.yclients.source import BlockedSource, LiveSource, MockSource, make_source

FIXTURE = Path(__file__).parent / "fixtures" / "report_example.csv"
MASTERS = {"Алексей", "Мария", "Сергей", "Ольга", "Павел"}
SALT = "0123456789abcdef-test-salt"


def bk(i, staff, client, day, length=60, att=CAME, online=False, created=None, services=(1000.0,)):
    start = datetime.combine(day, datetime.min.time()).replace(hour=10)
    return Booking(record_id=i, company_id=1, staff_id=staff, client_key=client, start=start,
                   length_min=length, created=created or start - timedelta(days=1), attendance=att,
                   online=online, services=tuple(Service("s", c) for c in services))


# ------------------------------------------------------------------ metric definitions

def test_fill_rate_counts_no_shows_by_setting():
    bs = [bk(1, 1, "a", date(2026, 2, 2), 60), bk(2, 1, "b", date(2026, 2, 2), 60, att=NO_SHOW)]
    assert m.fill_rate(bs, 240, ReportSettings()) == 50.0
    assert m.fill_rate(bs, 240, ReportSettings(fill_rate_counts_no_shows=False)) == 25.0
    assert m.fill_rate(bs, 0, ReportSettings()) is None  # never estimated


def test_average_check_uses_visits_only():
    bs = [bk(1, 1, "a", date(2026, 2, 2), services=(2000.0, 500.0)),
          bk(2, 1, "b", date(2026, 2, 3), services=(1500.0,)),
          bk(3, 1, "c", date(2026, 2, 4), att=NO_SHOW, services=(9999.0,))]
    assert m.average_check(bs) == 2000.0
    assert m.addon_services(bs) == 1


def test_new_clients_business_vs_master_scope():
    hist = [bk(1, 1, "a", date(2026, 1, 10)),   # a first came to master 1 in January
            bk(2, 2, "a", date(2026, 2, 5)),    # a's first visit to master 2
            bk(3, 2, "b", date(2026, 2, 6))]    # b is new to the business
    feb = (date(2026, 2, 1), date(2026, 2, 28))
    assert m.new_clients_by_master(hist, *feb, "business") == {2: 1}
    assert m.new_clients_by_master(hist, *feb, "master") == {2: 2}


def test_return_rate():
    bs = [bk(1, 1, "a", date(2026, 1, 5)), bk(2, 1, "a", date(2026, 2, 5)),
          bk(3, 1, "b", date(2026, 2, 6)), bk(4, 1, "c", date(2026, 2, 7), att=NO_SHOW)]
    assert m.return_rate(bs) == 50  # a came back, b did not; c never came


def test_channel_split():
    d = date(2026, 2, 2)
    bs = [bk(1, 1, "a", d, online=True, created=datetime(2026, 2, 2, 8)),
          bk(2, 1, "b", d, online=False)]
    assert m.channel_split(bs) == {"online": 1, "staff": 1, "same_day": 1, "in_advance": 1}


def test_fixture_comparator_tolerances():
    fixture = {r["master"]: {k: float(v) if k != "new_clients" else int(v) for k, v in r.items() if k != "master"}
               for r in csv.DictReader(FIXTURE.open(encoding="utf-8"))}
    close = {k: {**v, "fill_rate": v["fill_rate"] + 0.9, "average_check": v["average_check"] * 1.009}
             for k, v in fixture.items()}
    assert m.compare_to_fixture(close, fixture) == []
    off = {**close, "Павел": {**close["Павел"], "new_clients": 37}}
    assert m.compare_to_fixture(off, fixture) == ["Павел: new_clients 37 vs 38"]


# ------------------------------------------------------------------ engine: closed periods are frozen

@pytest.fixture
def engine(cfg):
    cfg.set(2026, 3, 1, 9, 0)  # Sunday; February is over
    return ReportEngine(cfg, MockSource(), MemoryWorkbook())


def test_closed_month_is_frozen_and_copied_once(engine):
    a = engine.monthly()
    assert a["available"] and a["month"] == "2026-02" and a["period_closed"] is True
    assert a["periods"] == {"return_rate": ["2026-01-01", "2026-02-28"], "other": ["2026-02-01", "2026-02-28"]}
    assert {r["master"] for r in a["masters"]} == MASTERS
    b = engine.monthly("2026-2")                      # same month, sloppy spelling
    assert b["from_store"] and b["masters"] == a["masters"]   # same question, same numbers (Y11)
    engine.monthly(refresh=True)                      # an operator recompute does not add rows either
    sheet = engine.wb.tabs[MONTH_TAB]
    assert len(sheet) == 1 + 5 and sheet[1][0] == "2026-02"   # stays text, not turned into a date


def test_monthly_text_matches_the_owner_layout_and_says_test_data(engine):
    p = engine.monthly()
    text = format_monthly(p)
    lines = text.split("\n")
    assert lines[0] == f"⚠ {MOCK_BANNER}"
    assert lines[2] == "Возвращаемость с 1.01 по 28.02. Остальные цифры с 1.02 по 28.02"
    assert "Алексей:\nВозвращаемость " in text and "•Новые клиенты" in text and " ₽" in text
    assert text.count("👍") >= 5  # best value marked per metric
    assert p["data_source"] == "mock" and "ТЕСТОВЫЕ" in p["warning"]
    assert all("(тест)" in r["location"] for r in p["masters"])


def test_last_full_week_with_previous_week_and_location_fill_rate(engine):
    w = engine.weekly()
    assert w["week_start"] == "2026-02-16"  # 1 March 2026 is a Sunday: last full week
    r = w["masters"][0]
    assert set(r["previous_week"]) >= {"fill_rate", "visits", "no_shows"}
    loc = w["locations"]["Точка 1 (тест)"]
    assert 0 < loc["fill_rate"] <= 100 and "fill_rate" in loc["previous_week"]      # Y7: per location too
    mine = [x for x in w["masters"] if x["location"] == "Точка 1 (тест)"]
    assert loc["visits"] == sum(x["visits"] for x in mine)
    assert parse_date(engine.wb.tabs[WEEK_TAB][1][0]) == date(2026, 2, 16)


# ------------------------------------------------------------------ engine: open periods are live

def test_running_period_is_live_marked_and_never_copied(cfg):
    cfg.set(2026, 3, 10, 15, 0)
    e = ReportEngine(cfg, MockSource(), MemoryWorkbook())
    a = e.monthly("2026-03")
    assert a["available"] and a["period_closed"] is False and a["as_of"] == "2026-03-10 15:00"
    assert "Месяц ещё не закончился" in format_monthly(a)
    assert "from_store" not in e.monthly("2026-03")               # computed again, not served as final
    e.weekly("2026-03-09")
    e.day_bookings()
    e.day_load()
    for tab in (MONTH_TAB, WEEK_TAB, DAY_TAB):
        assert tab not in e.wb.tabs or len(e.wb.tabs[tab]) <= 1      # no partial rows in the sheet


def test_day_row_is_written_once_the_day_is_over(cfg):
    cfg.set(2026, 3, 10, 22, 0)
    e = ReportEngine(cfg, MockSource(), MemoryWorkbook())
    evening = e.day_bookings()
    assert evening["period_closed"] is False
    cfg.set(2026, 3, 11, 9, 0)
    e.day_load()                                                  # the morning job's first report call
    rows = e.wb.tabs[DAY_TAB][1:]
    assert len(rows) == 2 and all(parse_date(r[0]) == date(2026, 3, 10) for r in rows)
    e.day_load()
    e.day_bookings("2026-03-10")
    assert len(e.wb.tabs[DAY_TAB]) == 3                           # still one row per location
    assert e.day_bookings("2026-03-10")["from_store"]


def test_failed_sheet_copy_is_retried_by_any_later_call(engine):
    engine.wb.fail = True
    a = engine.monthly()
    assert a["available"]                                         # the report itself does not depend on Google
    engine.wb.fail = False
    engine.day_load()                                             # a different report
    assert len(engine.wb.tabs[MONTH_TAB]) == 1 + 5


def test_future_and_unreadable_periods_are_refused_without_numbers(engine):
    for res in (engine.monthly("2026-13"), engine.monthly("март"), engine.monthly("2027-01"),
                engine.weekly("16.02.2026"), engine.day_bookings("2026-03-02")):
        assert res["available"] is False and res["bad_request"] is True and "masters" not in res
    assert engine.day_load("2026-03-02")["available"]             # tomorrow's load is a fair question


def test_day_blocks(engine):
    load = engine.day_load("2026-02-10")
    assert all(0 <= x["load_pct"] <= 100 for x in load["locations"] if x["load_pct"] is not None)
    loc = engine.day_bookings("2026-02-10")["locations"][0]
    assert loc["new_bookings"] == loc["online"] + loc["staff"] == loc["same_day"] + loc["in_advance"]
    assert len(engine.wb.tabs[DAY_TAB]) == 3  # header + one row per location


# ------------------------------------------------------------------ engine: no numbers on any failure (Y12)

def test_unreachable_shows_no_numbers(cfg):
    e = ReportEngine(cfg, BlockedSource())
    p = e.monthly("2026-02")
    assert p["available"] is False and "masters" not in p
    assert "недоступен" in format_monthly(p)
    assert not any(ch.isdigit() for ch in format_monthly(p))


def test_an_internal_error_is_unavailable_not_a_crash(cfg):
    class Broken(MockSource):
        def bookings(self, *a, **k):
            raise KeyError("some_field")
    p = ReportEngine(cfg, Broken()).weekly("2026-02-16")
    assert p["available"] is False and "internal error" in p["reason"] and "masters" not in p


def test_live_mode_without_locations_is_unavailable(cfg):
    cfg.yclients.mode = "live"
    p = ReportEngine(cfg, MockSource()).monthly("2026-02")
    assert p["available"] is False and "locations" in p["reason"]


def test_an_empty_answer_is_unavailable_not_a_report_of_zeros(cfg):
    class Empty(MockSource):
        def bookings(self, *a, **k):
            return []

        def working_minutes(self, *a, **k):
            return {}
    e = ReportEngine(cfg, Empty())
    assert e.monthly("2026-02")["available"] is False
    assert e.weekly("2026-02-16")["available"] is False


# ------------------------------------------------------------------ live adapter (no network)

RAW_RECORD = {
    "id": 555, "staff_id": 3, "datetime": "2026-02-10T12:00:00+03:00", "create_date": "2026-02-09 18:30:00",
    "seance_length": 3600, "attendance": 1, "online": True, "deleted": False,
    "client": {"id": 9876, "name": "Пётр Секретов", "phone": "+79161234567", "email": "p@x.ru"},
    "services": [{"id": 1, "title": "Стрижка", "cost": 2000}, {"id": 2, "title": "Борода", "cost": 800}],
    "comment": "звонить Петру на +79161234567",
}
PII = ("Пётр", "Секретов", "79161234567", "p@x.ru", "9876", "Петру")


def _live(handler, **kw):
    kw.setdefault("page_size", 1)
    return LiveSource("https://api.yclients.com/api/v1", "p", "u", SALT, transport=httpx.MockTransport(handler), **kw)


def _pages(*pages):
    def handler(req):
        i = int(req.url.params["page"]) - 1
        return httpx.Response(200, json={"success": True, "data": pages[i] if i < len(pages) else [],
                                         "meta": {"total_count": sum(map(len, pages))}})
    return handler


def test_adapter_drops_client_identity_and_only_reads():
    seen = []

    def handler(req):
        seen.append(req.method)
        return _pages([RAW_RECORD], [dict(RAW_RECORD, id=556)])(req)

    bs = _live(handler).bookings(1, date(2026, 2, 1), date(2026, 2, 28))
    assert len(bs) == 2 and bs[0].revenue == 2800 and bs[0].length_min == 60 and bs[0].online
    dump = json.dumps([b.__dict__ for b in bs], default=str, ensure_ascii=False)
    assert not any(secret in dump for secret in PII)
    assert set(seen) == {"GET"}  # Y2: read only


@pytest.mark.parametrize("field", ["seance_length", "attendance", "online", "create_date", "datetime", "services", "staff_id"])
def test_a_missing_field_fails_the_whole_call_and_names_the_field(field):
    """An unverified field name must surface as "unavailable", never as a default value in a report."""
    broken = {k: v for k, v in RAW_RECORD.items() if k != field}
    with pytest.raises(ReportUnavailable) as err:
        _live(_pages([RAW_RECORD], [broken])).bookings(1, date(2026, 2, 1), date(2026, 2, 28))
    msg = str(err.value)
    assert f"missing field '{field}'" in msg and "1 of 2" in msg
    assert not any(secret in msg for secret in PII)


def test_an_unreadable_value_fails_without_echoing_it():
    broken = dict(RAW_RECORD, datetime="Пётр Секретов +79161234567")
    with pytest.raises(ReportUnavailable) as err:
        _live(_pages([broken])).bookings(1, date(2026, 2, 1), date(2026, 2, 28))
    assert not any(secret in str(err.value) for secret in PII)


def test_a_wrong_field_name_never_becomes_a_report(cfg):
    class Renamed(MockSource):                      # the API calls the length something else
        def bookings(self, cid, start, end):
            raw = {k: v for k, v in RAW_RECORD.items() if k != "seance_length"} | {"length": 3600}
            return _live(_pages([raw])).bookings(cid, start, end)
    p = ReportEngine(cfg, Renamed()).monthly("2026-02")
    assert p["available"] is False and "seance_length" in p["reason"] and "masters" not in p


def test_not_json_bad_shape_and_endless_paging_are_unavailable(monkeypatch):
    with pytest.raises(ReportUnavailable, match="not JSON"):
        _live(lambda r: httpx.Response(200, text="<html>blocked</html>")).staff(1)
    with pytest.raises(ReportUnavailable, match="no data list"):
        _live(lambda r: httpx.Response(200, json={"success": True, "data": {"oops": 1}})).staff(1)
    with pytest.raises(ReportUnavailable, match="expected format"):
        _live(lambda r: httpx.Response(200, json={"success": True, "data": [{"name": "без id"}]})).staff(1)
    monkeypatch.setattr(source_mod, "MAX_PAGES", 5)
    forever = lambda r: httpx.Response(200, json={"success": True, "data": [RAW_RECORD], "meta": {}})  # noqa: E731
    with pytest.raises(ReportUnavailable, match="paging"):
        _live(forever).bookings(1, date(2026, 2, 1), date(2026, 2, 28))


def test_refused_and_unreachable_raise_unavailable():
    with pytest.raises(ReportUnavailable, match="refused"):
        _live(lambda r: httpx.Response(403, json={})).staff(1)

    def boom(req):
        raise httpx.ConnectError("blocked")
    with pytest.raises(ReportUnavailable, match="unreachable"):
        _live(boom).staff(1)
    with pytest.raises(ReportUnavailable, match="error 302"):     # redirects are not followed with the tokens
        _live(lambda r: httpx.Response(302, headers={"location": "https://elsewhere.example/"})).staff(1)


def test_live_source_refuses_weak_setups():
    ok = dict(base_url="https://api.yclients.com/api/v1", partner_token="p", user_token="u", client_salt=SALT)
    for bad, word in (({"client_salt": ""}, "SALT"), ({"client_salt": "short"}, "SALT"),
                      ({"base_url": "http://api.yclients.com/api/v1"}, "https"), ({"user_token": ""}, "tokens")):
        with pytest.raises(ReportUnavailable, match=word):
            LiveSource(**{**ok, **bad})


def test_make_source_never_raises_and_only_mock_means_mock(monkeypatch):
    for name in ("YCLIENTS_PARTNER_TOKEN", "YCLIENTS_USER_TOKEN", "YCLIENTS_CLIENT_SALT"):
        monkeypatch.setenv(name, "${" + name + "}")        # what Hermes passes for an unset variable
    live = make_source("live", "https://api.yclients.com/api/v1")
    assert isinstance(live, BlockedSource) and "tokens" in live.reason
    assert isinstance(make_source("mock"), MockSource)
    typo = make_source("lve")
    assert isinstance(typo, BlockedSource) and "lve" in typo.reason
    with pytest.raises(ReportUnavailable):
        typo.staff(1)


def test_live_source_has_no_write_methods():
    public = {n for n in dir(LiveSource) if not n.startswith("_")}
    assert public == {"staff", "bookings", "working_minutes"}
