"""Fixes from the first month of real use: days in words, notes, repeats, counting, texts in his voice."""
import json
from datetime import date

import httpx
import pytest

from secretary_tools.creative.writer import Writer
from secretary_tools.legal.calc import CalcError, evaluate, fmt
from secretary_tools.tasks.dates import describe, resolve_day
from secretary_tools.tasks.store import TaskError

TUE = date(2026, 12, 1)        # the fixed clock of the test config: Tuesday


@pytest.mark.parametrize("said, day", [
    ("сегодня", date(2026, 12, 1)), ("Завтра", date(2026, 12, 2)), ("послезавтра", date(2026, 12, 3)),
    ("в пятницу", date(2026, 12, 4)), ("вторник", date(2026, 12, 8)),      # a weekday is never today itself
    ("+3", date(2026, 12, 4)), ("через 10 дней", date(2026, 12, 11)), ("через неделю", date(2026, 12, 8)),
    ("19.12", date(2026, 12, 19)), ("5.01", date(2027, 1, 5)), ("28.11", date(2026, 11, 28)),
    ("2026-12-09", date(2026, 12, 9)), ("09.12.2026", date(2026, 12, 9)),
])
def test_day_in_words_is_resolved_by_code(said, day):
    assert resolve_day(said, TUE) == day


def test_unreadable_day_is_an_error():
    for bad in ("на следующей неделе", "31.02", "скоро"):
        with pytest.raises(ValueError):
            resolve_day(bad, TUE)


def test_day_is_described_for_the_owner():
    assert describe(date(2026, 12, 2), TUE) == "завтра, ср 02.12"
    assert describe(date(2026, 12, 14), TUE) == "пн 14.12"
    assert describe(date(2027, 1, 5), TUE) == "вт 05.01.2027"
    assert describe(None, TUE) == "без срока"


def test_tasks_take_the_word_not_a_date(store):
    a, b = store.add_tasks([{"text": "встреча", "due_date": "завтра"}, {"text": "турнир", "due_date": "19.12"}])
    assert (a.due_date, b.due_date) == (date(2026, 12, 2), date(2026, 12, 19))
    assert store.update_task(a.id, due_date="пятница").due_date == date(2026, 12, 4)
    with pytest.raises(TaskError):
        store.update_task(a.id, due_date="когда-нибудь")


def test_note_is_kept_and_never_planned(store):
    store.save_note("С Широ обсудили: цена обучения 90 т.р.", "Широ")
    store.save_note("Поставщик даёт скидку от 50 штук")
    assert [n["text"] for n in store.find_notes("широ обучение")] == ["С Широ обсудили: цена обучения 90 т.р."]
    assert len(store.find_notes()) == 2
    assert store.find_notes("аренда") == []
    plan = store.day_plan(TUE)
    assert plan["today"] == [] and store.all_local() == []
    with pytest.raises(TaskError):
        store.save_note("  ")


def test_monthly_repeat_makes_ordinary_tasks_once(store):
    r = store.add_repeat("Оплатить аренду", "month", 23, due_time="12")
    tasks = store.all_local()
    assert [(t.text, t.due_date, t.due_time) for t in tasks] == [("Оплатить аренду", date(2026, 12, 23), "12:00")]
    assert r["next_not_yet_created"] == "2027-01-23"
    store.materialise_repeats(); store.find("аренду"); store.day_plan(TUE)      # called often, nothing doubles
    assert len(store.all_local()) == 1
    assert store.stop_repeat(r["repeat_id"]) and store.list_repeats() == []
    assert not store.stop_repeat(r["repeat_id"])


def test_repeat_on_a_short_month_and_weekly(store):
    store.add_repeat("Отчёт", "month", 31)
    store.add_repeat("Планёрка", "week", 0)            # Mondays
    due = sorted((t.text, t.due_date) for t in store.all_local())
    assert ("Отчёт", date(2026, 12, 31)) in due
    assert [d for txt, d in due if txt == "Планёрка"] == [date(2026, 12, d) for d in (7, 14, 21, 28)] + [date(2027, 1, 4)]
    with pytest.raises(TaskError):
        store.add_repeat("x", "month", 40)


@pytest.mark.parametrize("expr, result", [
    ("15 × 12 × 2 000 × 70% × 40%", "100 800"), ("12 х 2000 * 0,4", "9 600"),
    ("(69 500 + 64 500) / 50", "2 680"), ("100 − 30", "70"), ("1/3", "0,33"),
])
def test_expression_is_counted_by_code(expr, result):
    assert fmt(evaluate(expr)) == result


@pytest.mark.parametrize("bad", ["", "2 ** 100", "__import__('os')", "выручка * 2", "1/0", "2 +", "a.b"])
def test_expression_takes_numbers_only(bad):
    with pytest.raises(CalcError):
        evaluate(bad)


def test_task_tools_for_the_chat(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    import asyncio
    from secretary_tools.tasks import server
    names = [t.name for t in asyncio.run(server.mcp.list_tools())]
    for n in ("save_note", "find_notes", "add_repeat", "list_repeats", "stop_repeat", "calculate"):
        assert n in names
    out = server.calculate([server.CalcLine(label="Выручка", expr="12 × 2000"), server.CalcLine(label="Доля", expr="24000 × 40%")])
    assert out["text"] == "Выручка: 12 × 2000 = 24 000\nДоля: 24000 × 40% = 9 600"
    assert server.calculate([server.CalcLine(label="x", expr="два плюс два")])["ok"] is False


# ---------------------------------------------------------------- texts in his voice
def model(seen, text="Аня, привет. Пришли, пожалуйста, график на январь до пятницы."):
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "anthropic/claude-opus-5.5", "supported_parameters": ["temperature"]}]})
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}], "usage": {"cost": 0.02}})
    return httpx.Client(transport=httpx.MockTransport(handle))


@pytest.fixture
def writer(cfg, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    seen = []
    return Writer(cfg, model(seen)), seen


def test_message_carries_what_was_learnt_about_his_tone(writer):
    w, seen = writer
    assert w.remember(rule="Без восклицательных знаков")["rules"] == 1
    w.remember(rule="Без восклицательных знаков")                       # the same remark twice is one rule
    w.remember(example="Коллеги, в субботу турнир. Начало в 12, жду всех к 11:30.")
    out = w.write("message", "напомнить Ане прислать график на январь до пятницы", to="Аня, администратор")
    assert out["ok"] and out["text"].startswith("Аня") and out["style_used"] == 2
    sent = seen[0]["messages"][1]["content"]
    assert "Без восклицательных знаков" in sent and sent.count("Без восклицательных") == 1
    assert "Коллеги, в субботу турнир" in sent and "КОМУ: Аня, администратор" in sent
    assert "напомнить Ане прислать график" in sent
    assert "never send it" in out["instruction"] and "NOTHING else" in out["instruction"]


def test_rewrite_keeps_source_and_wishes_apart(writer):
    w, seen = writer
    out = w.write("rewrite", "Друзья! 20 декабря турнир по покеру. Призы.", wishes="короче и без «друзья»")
    assert out["ok"]
    sent = seen[0]["messages"][1]["content"]
    assert sent.index("ИСХОДНЫЙ ТЕКСТ") < sent.index("ЕГО ПОЖЕЛАНИЯ") and "короче и без «друзья»" in sent


def test_writing_fails_closed(writer, cfg, monkeypatch):
    w, seen = writer
    assert w.write("message", "")["ok"] is False and w.write("poem", "x")["ok"] is False
    assert w.remember()["ok"] is False and seen == []
    monkeypatch.delenv("OPENROUTER_API_KEY")
    out = w.write("message", "написать Диме про договор")
    assert out["ok"] is False and "text" not in out


def test_only_the_newest_rules_are_sent(writer):
    w, seen = writer
    for i in range(40):
        w.remember(rule=f"Правило номер {i:02d}")
    st = w.style()
    assert len(st["rules"]) == 30 and st["rules"][-1] == "Правило номер 39" and "Правило номер 09" not in st["rules"]
