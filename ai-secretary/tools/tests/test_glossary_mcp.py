"""Glossary correction (S8) and the MCP servers' tool surface (Y1)."""
import asyncio
from pathlib import Path

import pytest

from secretary_tools import glossary
from secretary_tools.stt.glossary_fix import fix

TERMS = [
    {"canonical": "YCLIENTS", "variants": ["игрек клиентс", "иклайентс", "вайклиентс", "yclients"], "kind": "system"},
    {"canonical": "Northside", "variants": ["нортсайд", "норт сайд"], "kind": "brand"},
    {"canonical": "Green Hill", "variants": ["грин хилл", "грин хил"], "kind": "brand"},
    {"canonical": "Рустам", "variants": ["рустем"], "kind": "master"},
    {"canonical": "Алексей", "variants": [], "kind": "master"},
    {"canonical": "Мария", "variants": [], "kind": "master"},
]
SHIPPED = Path(__file__).parents[2] / "config" / "glossary.example.yaml"


def test_exact_and_multiword_variants():
    s = "выгрузи из игрек клиентс и позвони в норт сайд про тестеры грин хилл"
    assert fix(s, TERMS) == "выгрузи из YCLIENTS и позвони в Northside про тестеры Green Hill"


def test_fuzzy_single_word_against_misspellings():
    assert fix("отчёт из иклайенс за неделю", TERMS) == "отчёт из YCLIENTS за неделю"
    assert fix("спросить Рустема", TERMS) == "спросить Рустам"
    assert fix("обычные слова не трогаем", TERMS) == "обычные слова не трогаем"


def test_inflected_names_stay_as_spoken():
    """The fuzzy pass must not "correct" a correctly spelt name in another grammatical case."""
    for s in ("позвонить Алексею и Марии", "записать Марию к Алексею", "у Алексея выходной"):
        assert fix(s, TERMS) == s
    assert fix("алексей придёт", TERMS) == "Алексей придёт"       # exact name: only the case is fixed


def test_real_gigaam_spellings_with_shipped_glossary():
    """Spellings gigaam-v3-e2e-rnnt-Q8_0 produced for "YCLIENTS" on real voice notes (2026-11-21)."""
    terms = glossary.load(SHIPPED)
    assert fix("цифры из реклайнс, мероприятия", terms) == "цифры из YCLIENTS, мероприятия"
    assert fix("Отчёт запрашивал в Yuquince, то есть", terms) == "Отчёт запрашивал в YCLIENTS, то есть"
    assert fix("Юклайнс считает сам", terms) == "YCLIENTS считает сам"
    # ordinary words near the variants stay untouched
    for s in ("новые клиенты пришли", "сколько клиентов вернулось", "реклама в соцсетях", "запись онлайн"):
        assert fix(s, terms) == s


def test_shipped_glossary_holds_no_client_names():
    assert [t["canonical"] for t in glossary.load(SHIPPED)] == ["YCLIENTS"]


def test_a_name_is_inserted_literally_not_as_a_regex_template():
    terms = [{"canonical": r"A\1B \g<0>", "variants": ["странное имя"], "kind": ""}]
    assert fix("это странное имя тут", terms) == r"это A\1B \g<0> тут"


def test_glossary_add_merges(tmp_path):
    p = tmp_path / "g.yaml"
    glossary.add(p, "Северный берег", ["северный брег"], "partner")
    glossary.add(p, "северный берег", ["севернй берег"])
    (t,) = glossary.load(p)
    assert t["canonical"] == "Северный берег" and t["variants"] == ["севернй берег", "северный брег"]
    assert t["kind"] == "partner"


def test_glossary_refuses_variants_that_would_rewrite_ordinary_speech(tmp_path):
    p = tmp_path / "g.yaml"
    for bad in (["да"], ["и"], ["a" * 80], ["это уже целое предложение, а не имя"]):
        with pytest.raises(ValueError):
            glossary.add(p, "YCLIENTS", bad)
    with pytest.raises(ValueError):
        glossary.add(p, "x" * 80)
    assert glossary.load(p) == []                                   # nothing was written


def test_damaged_glossary_never_breaks_the_voice_path(tmp_path):
    p = tmp_path / "g.yaml"
    p.write_text("terms: [ {canonical: YCLIENTS, variants: [юклайнс]}, {variants: [без имени]}, просто строка ]\n", encoding="utf-8")
    assert [t["canonical"] for t in glossary.load(p)] == ["YCLIENTS"]
    assert fix("из юклайнс", glossary.load(p)) == "из YCLIENTS"
    p.write_text("terms: [unclosed\n", encoding="utf-8")
    assert glossary.load(p) == []


# ------------------------------------------------------------------ MCP surface

def _tools(mcp) -> dict:
    return {t.name: t for t in asyncio.run(mcp.list_tools())}


def test_report_server_exposes_only_fixed_read_functions(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    from secretary_tools.yclients.server import mcp
    tools = _tools(mcp)
    assert set(tools) == {"monthly_report", "weekly_report", "today_load", "bookings_today",
                          "save_daily_report", "daily_result"}   # the one writer stores parsed numbers only
    for t in tools.values():                       # frozen-or-live is decided by the period, not by a flag
        assert "refresh" not in t.inputSchema.get("properties", {})


def test_task_server_tools(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    from secretary_tools.tasks.server import mcp
    tools = _tools(mcp)
    assert {"add_tasks", "update_task", "find_tasks", "morning_plan", "evening_summary", "last_numbered_list",
            "weekly_digest", "glossary_list", "glossary_add", "save_idea_note"} <= set(tools)
    status = tools["update_task"].inputSchema["properties"]["status"]
    assert "moved" not in str(status) and "done" in str(status)     # a move is a date change, not a status


def test_task_tools_report_failure_instead_of_raising(monkeypatch, tmp_path):
    from secretary_tools.tasks import server

    def broken():
        raise RuntimeError("database is locked")
    monkeypatch.setattr(server, "store", broken)
    res = server.add_tasks([server.NewTask(text="задача")])
    assert res["ok"] is False and "RuntimeError" in res["error"] and "saved" not in res
    assert server.morning_plan("не дата")["ok"] is False
