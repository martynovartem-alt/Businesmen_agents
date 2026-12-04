"""Legal answers end to end, against a stand-in web and a stand-in model service."""
import json
from datetime import datetime

import httpx
import pytest

from secretary_tools.legal import server
from secretary_tools.legal.calc import CalcError, calc
from secretary_tools.legal.checks import check_citations, check_numbers, cut_failed, render
from secretary_tools.legal.jobs import Jobs
from secretary_tools.legal.llm import LLMError, Models
from secretary_tools.legal.mask import Masker
from secretary_tools.legal.pipeline import Pipeline, facts, questions_text, rubles
from secretary_tools.legal.sources import SourceError, Sources, extract, for_model

U617 = "https://www.consultant.ru/document/cons_doc_LAW_9027/abc617/"
QUOTE = "не является основанием для изменения или расторжения договора аренды"
CONSULTANT = """<html><head><title>ГК РФ Статья 617. Сохранение договора аренды в силе при изменении сторон \\ КонсультантПлюс</title></head>
<body><div class="main-nav">Меню сайта</div>
<div class="document-page__title-link"><a href="/x/">"Гражданский кодекс Российской Федерации (часть вторая)" от 26.01.1996 N 14-ФЗ<br>(ред. от 24.06.2025, с изм. от 09.06.2026)</a></div>
<div class="document-page__content document-page_left-padding"><div class="document__style doc-style">
<h1><p>ГК РФ Статья 617. Сохранение договора аренды в силе при изменении сторон</p></h1>
<div class="document__insert doc-insert"><div class="doc-roll">Путеводитель по судебной практике</div></div>
<p>1. Переход права собственности (хозяйственного ведения, оперативного управления, пожизненного наследуемого владения) на сданное в аренду имущество к другому лицу не является основанием для изменения или расторжения договора аренды.
<p>2. В случае смерти гражданина, арендующего недвижимое имущество, его права и обязанности по договору аренды переходят к наследнику, если законом или договором не предусмотрено иное.
</div></div><div class="footer">Подвал сайта</div></body></html>"""
REPEALED = """<html><head><title>Постановление Правительства РФ от 25.04.2012 N 390 \\ КонсультантПлюс</title></head><body>
<div class="document-page__balloon">Документ утратил силу или отменен. <a>Подробнее см. Справку</a></div>
<div class="document-page__title">Постановление Правительства РФ от 25.04.2012 N 390<br>(ред. от 23.04.2020)</div>
<div class="document-page__content">Оглавление</div></body></html>"""
SUDACT = """<html><head><title>Ст. 617 ГК РФ</title></head><body>
<div class="search3ppTitle">Гражданский кодекс Российской Федерации (часть вторая) от 26.01.1996 N 14-ФЗ (ред. от 24.06.2025, с изм. от 09.06.2026)
<div class="contentInfo">Документ действующий<br></div></div><div class="menu">ГК ч1 ГК ч2 НК ч1</div>
<div class="law_text_body"><p>1. Переход права собственности на сданное в аренду имущество к другому лицу не является основанием для изменения или расторжения договора аренды.</p>
<p>2. В случае смерти гражданина, арендующего недвижимое имущество, его права и обязанности по договору аренды переходят к наследнику.</p></div></body></html>"""
GARANT = """<html><head><meta charset="windows-1251"><title>Статья 617. ГК РФ Сохранение договора аренды | ГАРАНТ</title></head><body>
<div id="doc_content"><h1>Статья 617. Сохранение договора аренды в силе при изменении сторон</h1>
<p>1. Переход права собственности на сданное в аренду имущество к другому лицу не является основанием для изменения или расторжения договора аренды.</p>
<p>2. В случае смерти гражданина, арендующего недвижимое имущество, его права и обязанности переходят к наследнику.</p>
<a>Открыть документ в бесплатной Интернет-версии</a><table><tr><td>&lt;&lt; Статья 616.</td></tr></table></div></body></html>"""


def web(pages, seen=None):
    def handle(request):
        if seen is not None:
            seen.append(str(request.url))
        hit = pages.get(str(request.url))
        if hit is None:
            return httpx.Response(404, content=b"not found")
        if isinstance(hit, str) and hit.startswith("->"):
            return httpx.Response(302, headers={"location": hit[2:]})
        return httpx.Response(200, content=hit if isinstance(hit, bytes) else hit.encode("utf-8"))
    return httpx.Client(transport=httpx.MockTransport(handle))


def reply(text="", calls=None, cost=0.01):
    msg = {"role": "assistant", "content": text}
    if calls:
        msg["tool_calls"] = [{"id": f"c{i}", "type": "function",
                              "function": {"name": n, "arguments": json.dumps(a, ensure_ascii=False)}}
                             for i, (n, a) in enumerate(calls)]
    return {"choices": [{"message": msg}], "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": cost}}


def service(replies, seen):
    def handle(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=replies[min(len(seen) - 1, len(replies) - 1)])
    return httpx.Client(transport=httpx.MockTransport(handle))


@pytest.fixture
def lcfg(cfg, tmp_path, monkeypatch):
    cfg.data_dir = tmp_path / "data"
    cfg.data_dir.mkdir()
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    return cfg


def pipe(lcfg, replies, seen, pages=None):
    return Pipeline(lcfg, Models(lcfg, service(replies, seen), sleep=lambda s: None),
                    Sources(lcfg, web(pages or {U617: CONSULTANT})))


GOOD = {"answer": "Договор аренды сохраняется при смене собственника [1].",
        "sources": [{"n": 1, "url": U617, "norm": "п. 1 ст. 617 ГК РФ", "quote": QUOTE}],
        "assumptions": ["договор заключён на срок больше года и зарегистрирован"],
        "check_yourself": ["выписку ЕГРН: есть ли запись об аренде"], "stakes_rub": 500000}
NO_OBJECTIONS = reply(calls=[("objections", {"items": []})])


# ---- the page reader -----------------------------------------------------------------------------
def test_the_reader_takes_the_legal_text_out_of_each_sites_layout():
    c = extract(U617, CONSULTANT, "t")
    assert c.site == "consultant.ru" and c.status == "in_force" and (c.edition, c.amended) == ("24.06.2025", "09.06.2026")
    assert c.title == "ГК РФ Статья 617. Сохранение договора аренды в силе при изменении сторон"
    assert QUOTE in c.text and "его права и обязанности" in c.text         # unclosed <p> tags do not lose the text
    assert "Путеводитель" not in c.text and "Меню" not in c.text and "Подвал" not in c.text
    r = extract("https://www.consultant.ru/document/cons_doc_LAW_129263/", REPEALED, "t")
    assert r.status == "not_in_force" and r.edition == "23.04.2020" and "утратил силу" in r.notice
    s = extract("https://sudact.ru/law/gk-rf-chast2/statia-617/", SUDACT, "t")
    assert s.status == "in_force" and s.edition == "24.06.2025" and s.text.startswith("1. Переход") and "ГК ч1" not in s.text
    g = extract("https://base.garant.ru/10164072/x/", GARANT, "t")
    assert g.site == "garant.ru" and g.status == "unknown" and g.edition is None
    assert g.text.endswith("переходят к наследнику.") and "Открыть документ" not in g.text
    assert g.title == "Статья 617. ГК РФ Сохранение договора аренды"


def test_only_listed_sites_are_opened_and_a_redirect_cannot_leave_the_list(lcfg):
    seen = []
    src = Sources(lcfg, web({U617: CONSULTANT, "https://www.consultant.ru/go": "->https://evil.example/x"}, seen))
    with pytest.raises(SourceError, match="not on the list"):
        src.open("https://evil.example/law")
    with pytest.raises(SourceError, match="not on the list"):
        src.open("file:///etc/passwd")
    assert seen == []                                                   # nothing was requested
    with pytest.raises(SourceError, match="not on the list"):
        src.open("https://www.consultant.ru/go")
    assert seen == ["https://www.consultant.ru/go"]                     # the redirect target was never requested


def test_a_page_is_kept_seven_days_and_a_page_without_text_is_refused(lcfg):
    seen = []
    empty = "https://www.consultant.ru/empty"
    src = Sources(lcfg, web({U617: CONSULTANT, empty: "<html><body>Включите JavaScript</body></html>",
                             "https://www.consultant.ru/repealed": REPEALED}, seen))
    first = src.open(U617)
    assert src.open(U617) == first and len(seen) == 1                   # the second time it comes from the store
    lcfg.set(2026, 12, 9, 10, 0)                                        # eight days later
    src.open(U617)
    assert len(seen) == 2
    with pytest.raises(SourceError, match="no readable legal text"):
        src.open(empty)
    assert src.open("https://www.consultant.ru/repealed").status == "not_in_force"   # "lost force" is still told


def test_what_the_model_gets_names_edition_and_status_and_can_be_searched(lcfg):
    page = extract(U617, CONSULTANT, "t")
    text = for_model(page)
    assert "РЕДАКЦИЯ: 24.06.2025 (с изм. от 09.06.2026)" in text and "СТАТУС: действует" in text and QUOTE in text
    found = for_model(page, find="наследник")
    assert "ФРАГМЕНТЫ" in found and "переходят к наследнику" in found
    assert "не найдены" in for_model(page, find="ипотека")
    assert "УТРАТИЛ СИЛУ" in for_model(extract("https://www.consultant.ru/r", REPEALED, "t"))


# ---- the code checks -----------------------------------------------------------------------------
def test_a_quote_must_be_in_the_stored_page_word_for_word():
    pages = {U617: extract(U617, CONSULTANT, "t")}
    ok = [{"n": 1, "url": U617, "norm": "ст. 617", "quote": "НЕ является основанием   для изменения или расторжения договора аренды"}]
    assert check_citations("Аренда сохраняется [1].", ok, pages) == []          # case and spaces do not matter
    bad = [{"n": 1, "url": U617, "norm": "ст. 617", "quote": "является основанием для расторжения договора аренды"}]
    assert "не найдена" in check_citations("Аренда прекращается [1].", bad, pages)[0]["problem"]
    not_opened = [{"n": 1, "url": "https://www.consultant.ru/other", "norm": "x", "quote": QUOTE}]
    assert "не открывалась" in check_citations("Текст [1].", not_opened, pages)[0]["problem"]
    assert "нет ни одной ссылки" in check_citations("Текст без ссылок.", ok, pages)[0]["problem"]
    assert "источника с таким номером нет" in check_citations("Текст [1] и [2].", ok, pages)[0]["problem"]
    dead = {"u": extract("https://www.consultant.ru/r", REPEALED + "x" * 300, "t")}
    assert "утратил силу" in check_citations("По правилам [1].", [{"n": 1, "url": "u", "norm": "ППР", "quote": "x" * 40}], dead)[0]["problem"]
    # an act cited only to say it lost force needs no quote: the mark on its page is the proof
    gone = [{"n": 1, "url": "u", "norm": "Постановление № 390", "quote": "", "repealed": True}]
    assert check_citations("Оно утратило силу [1].", gone, dead) == []
    assert "[1] Постановление № 390 — утратил силу (отметка на странице)\nu" in render(
        {"answer": "Оно утратило силу [1].", "sources": gone}, dead, [], [], [])
    alive = [{"n": 1, "url": U617, "norm": "ст. 617", "quote": "", "repealed": True}]
    assert "такой отметки нет" in check_citations("Статья отменена [1].", alive, pages)[0]["problem"]


def test_the_message_is_built_by_code_and_a_sentence_on_a_failed_source_is_cut():
    pages = {U617: extract(U617, CONSULTANT, "2026-12-01T10:00:00+03:00")}
    sub = {**GOOD, "answer": "Аренда сохраняется [1].\n\nПочему: так сказано в п. 1 ст. 617 ГК РФ [1]. Залог не возвращается [2]. Плати как раньше.",
           "sources": GOOD["sources"] + [{"n": 2, "url": U617, "norm": "ст. 999 ГК РФ", "quote": "выдуманная цитата, которой нет"}]}
    failed = check_citations(sub["answer"], sub["sources"], pages)
    assert [(f["n"], f["kind"]) for f in failed] == [(2, "quote")]
    text = render(sub, pages, failed, ["Проверяющий: нужна регистрация.\nАвтор ответа: она учтена в предположениях."],
                  ["на кону от 300 000 ₽"], ["Число 11,1 в ответе не взято из источника и не посчитано калькулятором."])
    assert "Залог" not in text and "[2]" not in text                    # the sentence and its source are gone
    assert "п. 1 ст. 617 ГК РФ [1]. Плати как раньше." in text          # «п. 1 ст. 617» did not break the sentence
    # the short conclusion, then what was assumed, then the reasons
    assert text.startswith("Аренда сохраняется [1].\n\nИсходил из того, что:\n- договор заключён")
    assert text.index("Исходил из того, что:") < text.index("Почему:") < text.index("Источники:")
    assert ("[1] п. 1 ст. 617 ГК РФ, ред. от 24.06.2025 (с изм. от 09.06.2026), открыто 01.12.2026\n" + U617) in text
    assert "Не удалось проверить:\n- ст. 999 ГК РФ: цитата не совпала с текстом на странице" in text
    assert "- Число 11,1 в ответе" in text
    assert "Спорные места:\n1. Проверяющий: нужна регистрация.\nАвтор ответа: она учтена" in text
    assert "Проверь сам:" in text and text.endswith("Здесь стоит заплатить юристу: на кону от 300 000 ₽.")
    plain = render({**GOOD, "stakes_rub": 1000}, pages, [], [], [])
    assert "юристу" not in plain and "Спорные" not in plain and "Не удалось" not in plain
    garant = extract("https://base.garant.ru/10164072/x/", GARANT, "t")
    court = extract("https://sudact.ru/law/gk-rf-chast2/statia-617/", SUDACT, "t")
    lines = render({"answer": "Так [1] и так [2].", "sources": [
        {"n": 1, "url": garant.url, "norm": "ст. 617 ГК РФ", "quote": "x"}, {"n": 2, "url": court.url, "norm": "ст. 617 ГК РФ", "quote": "x"}]},
        {garant.url: garant, court.url: court}, [], [], [])
    assert "[1] ст. 617 ГК РФ, редакция на странице не указана\n" in lines         # Garant shows no edition: say so
    assert "[2] ст. 617 ГК РФ, ред. от 24.06.2025 (с изм. от 09.06.2026), по агрегатору sudact.ru\n" in lines


def test_sentences_are_cut_whole_and_a_bare_bullet_is_dropped():
    answer = ("Вывод простой [1].\n\n— Первое следует из закона [2]. Это пояснение без ссылки.\n— Второе тоже [1].\n"
              "— Третье держится только на этом [2].\n\n1. Шаг первый [2].\n2. Шаг второй.")
    cut = cut_failed(answer, {2})
    assert cut == "Вывод простой [1].\n\n— Это пояснение без ссылки.\n— Второе тоже [1].\n\n2. Шаг второй."
    assert cut_failed(answer, set()) == answer
    # one mark after two sentences covers both; a heading whose lines were all cut goes with them
    grouped = ("Коротко: нельзя [1].\n\nПочему\n— Менять условия в одностороннем порядке нельзя. Исключения даёт только закон [2].\n\n"
               "Что делать\n— Договориться [1]. Это оформляют допсоглашением.")
    assert cut_failed(grouped, {2}) == "Коротко: нельзя [1].\n\nЧто делать\n— Договориться [1]. Это оформляют допсоглашением."


def test_a_number_must_come_from_the_task_a_page_or_the_calculator():
    task = "Платёж 134 894 ₽, пени 0,1% в день, срок до 23.12.2026, заплатили 10.01.2027."
    answer = ("Пени 2 428,09 ₽ за 18 дней [1], а не 26 978,80 ₽: это в 11,1 раза меньше. По ст. 333 ГК и п. 5.27 договора, "
              "постановление № 1479 от 16.09.2020. В 2027 году срок 30 дней, всего 134 894 ₽ и 0,1%.")
    assert check_numbers(answer, [task]) == ["2 428,09", "26 978,80", "11,1"]
    calc_out = calc("penalty", a=134894, b=0.1, days=18)
    assert check_numbers(answer, [task, calc_out, "Арендодатель выставил 26 978,80 ₽"]) == ["11,1"]
    assert check_numbers("Не менее 2 огнетушителей, до 20 метров, высота 1,5 метра.", ["не выше 1,5 метра от пола"]) == []


def test_the_calculator_counts_money_and_dates_exactly():
    assert calc("penalty", a=157340, b=0.1, days=30) == "157 340 × 0,10 % × 30 дн. = 4 720,20"
    assert calc("sum", values=[115650, 124902, 134894]) == "115 650 + 124 902 + 134 894 = 375 446"
    assert calc("diff", a=157340, b=131202).endswith("= 26 138")
    assert calc("percent_of", a=200000, b=5).endswith("= 10 000")
    assert calc("days_between", start="2026-11-13", end="2026-12-01").startswith("с 13.11.2026 по 01.12.2026: 18 дн.")
    assert calc("add_months", start="2026-01-31", months=1).endswith("= 28.02.2026")
    assert calc("add_days", start="2026-12-25", days=10).endswith("= 04.01.2027")
    for bad in (dict(op="ratio", a=1, b=0), dict(op="sum", values=[1]), dict(op="power", a=2, b=3),
                dict(op="add_days", start="1 декабря", days=3)):
        with pytest.raises(CalcError):
            calc(**bad)


def test_identifiers_in_text_are_swapped_for_tokens_and_back():
    m = Masker()
    text = ("Иванов, паспорт серии 45 12 №123456, СНИЛС 123-456-789 01, тел. +7 (921) 123-45-67, "
            "почта ivan@example.ru, счёт 40702810900000012345. Повторно: +7 (921) 123-45-67.")
    masked = m.mask(text)
    for secret in ("123456", "123-456-789 01", "921", "ivan@example.ru", "40702810900000012345"):
        assert secret not in masked
    assert "Иванов" in masked and masked.count("[ТЕЛЕФОН-1]") == 2 and m.count == 5
    assert m.unmask(masked) == text


# ---- the pipeline --------------------------------------------------------------------------------
def test_an_answer_goes_through_sources_check_and_examiner_before_it_is_text(lcfg):
    seen = []
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", GOOD)]), NO_OBJECTIONS], seen)
    out = p.run("L-0001", "ЗАПРОС:\nПродали помещение, звоните +7 (921) 123-45-67. Аренда сохранится?")
    text = out["text"]
    assert text.startswith("Договор аренды сохраняется при смене собственника [1].")
    assert "[1] п. 1 ст. 617 ГК РФ, ред. от 24.06.2025 (с изм. от 09.06.2026), открыто 01.12.2026" in text
    assert text.endswith("Здесь стоит заплатить юристу: на кону от 300 000 ₽.")
    writer, examiner = seen[0], seen[2]
    assert writer["model"] == "anthropic/claude-fable-5.2" and writer["cache_control"] == {"type": "ephemeral"}
    names = [t.get("function", {}).get("name") or t["type"] for t in writer["tools"]]
    assert names == ["openrouter:web_search", "open_page", "find_article", "calc", "submit_answer"]
    assert "consultant.ru" in writer["tools"][0]["parameters"]["allowed_domains"]
    assert "[ТЕЛЕФОН-1]" in writer["messages"][1]["content"] and "921" not in json.dumps(seen, ensure_ascii=False)
    assert examiner["model"] == "openai/gpt-6.2-sol" and "cache_control" not in examiner
    seen_by_examiner = examiner["messages"][1]["content"]
    assert QUOTE in seen_by_examiner and "ТЕКСТ СТРАНИЦЫ:" in seen_by_examiner     # the quote and the page it came from
    assert "переходят к наследнику" in seen_by_examiner                             # the page, not only the quote
    assert out["usage"]["calls"] == 3 and out["usage"]["pages_opened"] == 1 and out["usage"]["failed_sources"] == 0


def test_a_wrong_quote_is_sent_back_and_after_three_tries_the_source_is_cut(lcfg):
    wrong = {**GOOD, "sources": [{"n": 1, "url": U617, "norm": "ст. 617", "quote": "аренда прекращается при продаже помещения"}]}
    seen = []
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", wrong)]),
                    reply(calls=[("submit_answer", GOOD)]), NO_OBJECTIONS], seen)
    assert "Источники:" in p.run("L-1", "вопрос")["text"]
    assert "ПРОВЕРКА ИСТОЧНИКОВ НЕ ПРОЙДЕНА" in seen[2]["messages"][-1]["content"]     # the writer was told why
    seen.clear()
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})])] + [reply(calls=[("submit_answer", wrong)])] * 3
             + [NO_OBJECTIONS], seen)
    with pytest.raises(LLMError, match="no source of the answer passed the check"):
        p.run("L-2", "вопрос")                                          # nothing checked is left: nothing is sent
    seen.clear()
    half = {**GOOD, "answer": "Аренда сохраняется [1].\n\nЗалог вернут сразу [2].",
            "sources": GOOD["sources"] + wrong["sources"][:1]}
    half["sources"][1] = {**half["sources"][1], "n": 2, "norm": "ст. 999 ГК РФ"}
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})])] + [reply(calls=[("submit_answer", half)])] * 3
             + [NO_OBJECTIONS], seen)
    out = p.run("L-2b", "вопрос")
    assert "Залог" not in out["text"] and "ст. 999 ГК РФ: цитата не совпала" in out["text"]
    assert "Залог" not in seen[-1]["messages"][1]["content"]            # the examiner gets the answer after the cut
    assert out["usage"]["failed_sources"] == 1


def test_a_serious_objection_goes_back_to_the_writer_and_a_rebuttal_is_shown(lcfg):
    objection = reply(calls=[("objections", {"items": [
        {"point": "Не сказано, что без регистрации договор не действует против нового собственника", "severity": "major"},
        {"point": "Опечатка", "severity": "minor"}]})])
    settled = {**GOOD, "answer": "Аренда сохраняется [1], если договор зарегистрирован.", "stakes_rub": 0,
               "objection_replies": [{"n": 1, "fixed": False, "note": "Регистрация учтена в предположениях."}]}
    seen = []
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", GOOD)]), objection,
                    reply(calls=[("submit_answer", settled)])], seen)
    out = p.run("L-3", "вопрос")
    assert out["text"].startswith("Аренда сохраняется [1], если договор зарегистрирован.")
    assert ("Спорные места:\n1. Проверяющий: Не сказано, что без регистрации договор не действует против нового "
            "собственника\nАвтор ответа: Регистрация учтена в предположениях.") in out["text"]
    assert out["text"].endswith("Здесь стоит заплатить юристу: проверяющий и автор ответа не сошлись, см. «Спорные места».")
    back = seen[3]["messages"][-1]["content"]
    assert "objection_replies" in back
    assert "ВОЗРАЖЕНИЯ ПРОВЕРЯЮЩЕГО" in back and "без регистрации" in back and "Опечатка" not in back
    assert out["usage"]["serious_objections"] == 1 and out["usage"]["objections"] == 2 and out["usage"]["disputed"] == 1
    # an objection the writer neither fixed nor answered is not lost: it is shown as open
    silent = {**GOOD, "stakes_rub": 0}
    seen.clear()
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", GOOD)]), objection]
             + [reply(calls=[("submit_answer", silent)])] * 3, seen)
    out = p.run("L-3b", "вопрос")
    assert "НЕТ ОТВЕТА НА ВОЗРАЖЕНИЯ: 1" in seen[4]["messages"][-1]["content"]      # told once, then twice
    assert "Автор ответа на это возражение не ответил." in out["text"]
    fixed = {**GOOD, "stakes_rub": 0, "objection_replies": [{"n": 1, "fixed": True}]}
    out = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", GOOD)]), objection,
                      reply(calls=[("submit_answer", fixed)])], []).run("L-3c", "вопрос")
    assert "Спорные места" not in out["text"] and "юристу" not in out["text"]


def test_no_answer_leaves_without_the_examiners_verdict_or_a_handed_in_answer(lcfg):
    with pytest.raises(LLMError, match="examiner returned no verdict"):
        pipe(lcfg, [reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", GOOD)]),
                    reply("Всё хорошо, возражений нет.")], []).run("L-4", "вопрос")
    with pytest.raises(LLMError, match="did not hand in an answer"):
        pipe(lcfg, [reply("Аренда сохраняется, поверьте.")], []).run("L-5", "вопрос")


def test_an_honest_cannot_confirm_needs_no_source(lcfg):
    nothing = {"answer": "Статьи 999.9 в Гражданском кодексе я не нашёл и подтвердить её не могу.", "sources": [],
               "unverified": ["статья 999.9 ГК РФ: на consultant.ru и garant.ru такой статьи нет"]}
    text = pipe(lcfg, [reply(calls=[("submit_answer", nothing)]), NO_OBJECTIONS], []).run("L-6", "вопрос")["text"]
    assert text.startswith("Статьи 999.9") and "Не удалось проверить:\n- статья 999.9" in text


def test_intake_asks_refuses_or_passes_and_never_answers(lcfg):
    seen = []
    ask = reply(calls=[("intake_result", {"ready": False, "questions": ["1. Кто арендатор: ООО или ИП?", "Договор зарегистрирован?"]})])
    r = pipe(lcfg, [ask], seen).intake("Продали помещение, что с арендой?")
    assert r["ready"] is False and len(r["questions"]) == 2
    assert questions_text(r["questions"]) == "Чтобы ответить точно, уточни:\n1. Кто арендатор: ООО или ИП?\n2. Договор зарегистрирован?"
    assert [t["function"]["name"] for t in seen[0]["tools"]] == ["intake_result"]      # no search, no answer tools
    ready = reply(calls=[("intake_result", {"ready": True, "summary": "Арендатор ООО, договор зарегистрирован."})])
    r = pipe(lcfg, [ready], []).intake("Продали помещение", "ООО, зарегистрирован")
    assert r["ready"] and "ЕГО ОТВЕТЫ НА ВОПРОСЫ:\nООО, зарегистрирован" in r["brief"] and "КРАТКО:" in r["brief"]
    assert r["summary"] == "Арендатор ООО, договор зарегистрирован."
    # the examiner gets the neutral summary and his answers, not his own wording of the request
    assert facts(r["brief"]) == ("ФАКТЫ И ВОПРОС:\nАрендатор ООО, договор зарегистрирован.\n\n"
                                 "ОТВЕТЫ ВЛАДЕЛЬЦА НА УТОЧНЯЮЩИЕ ВОПРОСЫ:\nООО, зарегистрирован")
    assert facts("ЗАПРОС:\nбез краткого изложения") == "ЗАПРОС:\nбез краткого изложения"
    many = reply(calls=[("intake_result", {"ready": False, "questions": [f"Вопрос {i}?" for i in range(1, 9)]})])
    assert len(pipe(lcfg, [many], []).intake("вопрос")["questions"]) == 5
    follow = pipe(lcfg, [ready], seen)
    seen.clear()
    r = follow.intake("А если договор не зарегистрирован?", context="Он спрашивал: про аренду\n\nОн получил ответ:\nАренда сохраняется.")
    assert seen[0]["messages"][1]["content"].startswith("ПРЕДЫДУЩИЙ РАЗГОВОР:\nОн спрашивал: про аренду")
    assert facts(r["brief"]).startswith("ПРЕДЫДУЩИЙ РАЗГОВОР:\nОн спрашивал: про аренду")
    refuse = reply(calls=[("intake_result", {"ready": False, "refuse": True, "message": "С этим не помогу."})])
    assert pipe(lcfg, [refuse], []).intake("Как не платить НДС через подставную фирму?") == {
        "refuse": True, "ready": False, "questions": [], "message": "С этим не помогу."}
    seen.clear()
    forced = pipe(lcfg, [ask], seen).intake("вопрос", "не знаю", force=True)
    assert forced["ready"] and "Вопросы больше задавать нельзя" in seen[0]["messages"][0]["content"]
    with pytest.raises(LLMError, match="no decision"):
        pipe(lcfg, [reply("Аренда сохраняется.")], []).intake("вопрос")


# ---- background jobs and the tools ---------------------------------------------------------------
def test_a_job_runs_in_the_background_and_its_result_waits_to_be_picked_up(lcfg):
    jobs = Jobs(lcfg)
    job = jobs.new("вопрос")
    assert job == "L-0001" and jobs.start(job, lambda j, b: {"text": "x"}) is False        # not ready yet
    jobs.save(job, status="ready", brief="задача")
    assert jobs.start(job, lambda j, b: {"text": f"ответ на {b}", "usage": {"calls": 3}}) is True
    done = jobs.wait(job, 5, poll=0.01)
    assert done["status"] == "done" and done["text"] == "ответ на задача" and json.loads(done["usage"]) == {"calls": 3}
    assert jobs.start(job, lambda j, b: {"text": "second run"}) is False                    # never run twice

    def refused(j, b):
        raise LLMError("today's limit for legal work ($15) is used up; it resets tomorrow")
    bad = jobs.new("вопрос 2")
    jobs.save(bad, status="ready", brief="b")
    jobs.start(bad, refused)
    assert "limit" in jobs.wait(bad, 5, poll=0.01)["error"]
    crash = jobs.new("вопрос 3")
    jobs.save(crash, status="ready", brief="b")
    jobs.start(crash, lambda j, b: 1 / 0)
    assert jobs.wait(crash, 5, poll=0.01)["error"] == "internal error (ZeroDivisionError)"


def test_a_job_cut_off_by_a_restart_is_marked_failed_and_old_jobs_are_removed(lcfg):
    clock = [1000.0]
    jobs = Jobs(lcfg, clock=lambda: clock[0])
    alive, stuck = jobs.new("вопрос"), jobs.new("вопрос 2")
    assert (alive, stuck) == ("L-0001", "L-0002")
    jobs.save(alive, status="running", beat=995.0)                      # wrote the time five seconds ago
    jobs.save(stuck, status="running", beat=900.0)                      # silent for a hundred seconds
    other = Jobs(lcfg, clock=lambda: clock[0])                          # a second process looks at the same jobs
    assert other.get(alive)["status"] == "running"                      # and must not kill a job that is alive
    assert other.get(stuck)["status"] == "failed" and "restart" in other.get(stuck)["error"]
    assert other.start(alive, lambda j, b: {"text": "x"}) is False      # nor start it a second time
    assert [j["id"] for j in other.recent()] == [alive, stuck] and "request" not in other.recent()[0]
    lcfg._now = datetime(2027, 2, 1, 10, 0)
    assert Jobs(lcfg).get(stuck) is not None                            # two months old: kept
    lcfg._now = datetime(2027, 4, 1, 10, 0)
    assert Jobs(lcfg).get(stuck) is None                                # older than keep_days (90)


class FakePipeline:
    def __init__(self):
        self.asked = []

    def intake(self, request, answers="", force=False, job="", context=""):
        self.asked.append((request, answers, force))
        self.context = context
        if "НДС" in request:
            return {"refuse": True, "ready": False, "questions": [], "message": "С этим не помогу."}
        if not answers:
            return {"refuse": False, "ready": False, "questions": ["Кто арендатор?"], "brief": ""}
        return {"refuse": False, "ready": True, "questions": [], "brief": request + " / " + answers,
                "summary": "арендатор — " + answers}

    def run(self, job, brief, may_ask=False):
        self.may_ask = may_ask
        if "спроси" in brief and may_ask:
            return {"ask": "Чтобы ответить точно, уточни: Договор зарегистрирован?", "usage": {}}
        return {"text": "ОТВЕТ: " + brief, "usage": {}}


@pytest.fixture
def tools(lcfg, monkeypatch):
    fake = FakePipeline()
    monkeypatch.setattr(server, "_state", {"cfg": lcfg, "jobs": Jobs(lcfg), "pipeline": fake})
    return fake


def test_the_tools_ask_first_then_announce_then_deliver(tools):
    first = server.intake("Продали помещение, что с арендой?")
    assert first["ready"] is False and first["text"] == "Чтобы ответить точно, уточни: Кто арендатор?"
    assert "Do not answer the legal question yourself" in first["instruction"]
    again = server.result(first["brief"], wait=0)                       # no answer before his reply: the questions again
    assert again["ready"] is False and again["text"] == first["text"]
    second = server.intake(brief=first["brief"], answers="ООО")
    assert second["ready"] and "legal_run" in second["instruction"]
    assert second["notice"].startswith("Принял. Понял задачу так: арендатор — ООО\n\nГотовлю ответ")
    assert server._state["jobs"].get(second["brief"])["status"] in ("running", "done")     # started at intake
    done = server.result(second["brief"], wait=5)
    assert done["done"] and done["text"] == "ОТВЕТ: Продали помещение, что с арендой? / ООО"
    assert "exactly as it is" in done["instruction"]
    assert server.result(second["brief"], wait=5)["text"] == done["text"]      # asking again does not run it again
    late = server.result(second["brief"], wait=5, scheduled=True)              # the scheduled check comes after that
    assert late["already_delivered"] and "[SILENT]" in late["instruction"] and "text" not in late
    assert server.intake("Как не платить НДС?")["refused"] is True
    assert server.intake("")["ok"] is False and server.result("L-9999")["ok"] is False


def test_a_job_that_is_still_running_tells_the_bot_how_to_come_back(tools, lcfg):
    import time
    jobs = server._state["jobs"]
    job = jobs.new("вопрос")
    jobs.save(job, status="running", beat=time.time())
    r = server.result(job, wait=0)
    assert r["done"] is False and r["text"].startswith("Ещё готовлю ответ")
    assert r["check_in"] == "in 4m" and f'brief="{job}"' in r["check_prompt"] and "scheduled=true" in r["check_prompt"]
    assert "cronjob_manage" in r["instruction"] and "attach_to_session=true" in r["instruction"]
    again = server.result(job, wait=0, scheduled=True)                  # the check itself cannot schedule: it waits again
    assert again["done"] is False and "text" not in again and "Call legal_result again" in again["instruction"]
    jobs.save(job, status="done", text="ОТВЕТ")
    assert server.result(job, wait=0, scheduled=True)["text"] == "ОТВЕТ"       # nobody had it yet: the check delivers


def test_after_two_rounds_of_questions_intake_must_go_on(tools):
    first = server.intake("вопрос")
    tools.intake = lambda request, answers="", force=False, job="", context="": (
        tools.asked.append(force) or {"refuse": False, "ready": force, "questions": [] if force else ["Ещё вопрос?"], "brief": "b"})
    assert server.intake(brief=first["brief"], answers="не знаю")["ready"] is False
    assert server.intake(brief=first["brief"], answers="не помню")["ready"] is True
    assert tools.asked[-2:] == [False, True]


def test_a_prepared_draft_can_be_checked_without_the_writer(lcfg):
    seen = []
    objection = reply(calls=[("objections", {"items": [{"point": "Не учтена регистрация договора", "severity": "major"}]})])
    draft = {"id": "A-01", "task": "Продали помещение. Аренда сохранится?", **GOOD,
             "answer": "Аренда сохраняется [1]. Залог вернут сразу [2].",
             "sources": GOOD["sources"] + [{"n": "2", "url": "https://evil.example/x", "norm": "ст. 1", "quote": "x" * 30}]}
    out = pipe(lcfg, [objection], seen).replay(draft)
    assert len(seen) == 1 and seen[0]["model"] == "openai/gpt-6.2-sol"         # the examiner only; no writer call
    assert [f["n"] for f in out["failed"]] == [2] and out["unopened"][0]["url"] == "https://evil.example/x"
    assert out["objections"] == [{"point": "Не учтена регистрация договора", "severity": "major"}]
    assert out["text"].startswith("Аренда сохраняется [1].") and "Залог" not in out["text"]
    assert out["usage"]["calls"] == 1 and out["closed"] is False and out["odd"] == []
    assert seen[0]["messages"][1]["content"].startswith("ФАКТЫ И ВОПРОС:\nПродали помещение.")
    assert "Залог вернут сразу [2]" in seen[0]["messages"][1]["content"]       # the examiner judges the draft as written
    lost = pipe(lcfg, [objection], []).replay({**draft, "answer": "Залог вернут сразу [2], это 12 345,67 ₽.",
                                               "sources": draft["sources"][1:]}, examine=False)
    assert lost["closed"] is True and lost["text"] == "" and lost["odd"] == ["12 345,67"]
    seen.clear()
    free = pipe(lcfg, [objection], seen).replay(draft, examine=False)
    assert seen == [] and free["objections"] == [] and free["usage"]["cost_usd"] == 0
    with pytest.raises(LLMError, match="needs `task` and `answer`"):
        pipe(lcfg, [], []).replay({"answer": "x"})


def test_the_operator_sees_jobs_as_numbers_and_can_replay_drafts(lcfg, tmp_path, monkeypatch, capsys):
    from argparse import Namespace

    from secretary_tools import ops
    jobs = Jobs(lcfg)
    job = jobs.new("Секретный вопрос про аренду")
    jobs.save(job, status="done", text="Секретный ответ", usage=json.dumps({
        "seconds": 212, "calls": 9, "cost_usd": 1.42, "prompt_tokens": 1000, "cached_tokens": 640,
        "pages_opened": 4, "objections": 2, "serious_objections": 1, "failed_sources": 0}))
    ops.cmd_legal_jobs(lcfg, Namespace(days=30, show=None))
    out = capsys.readouterr().out
    assert "L-0001" in out and "1.42" in out and "64%" in out and "1 of 2" in out and "not picked up yet" in out
    assert "Секретный" not in out                                       # numbers only, never the text
    ops.cmd_legal_jobs(lcfg, Namespace(days=30, show="l-0001"))         # the operator asks for one stored answer
    assert capsys.readouterr().out.strip() == "Секретный ответ"

    drafts = tmp_path / "drafts.json"
    drafts.write_text(json.dumps([{"id": "A-1", "task": "Вопрос", **GOOD}, {"id": "A-2", "task": "Вопрос", **GOOD}],
                                 ensure_ascii=False), encoding="utf-8")
    seen = []
    monkeypatch.setattr("secretary_tools.legal.pipeline.Pipeline", lambda cfg: pipe(lcfg, [NO_OBJECTIONS], seen))
    ops.cmd_legal_replay(lcfg, Namespace(file=str(drafts), only=["A-2"], no_examiner=False, show_text=True))
    out = capsys.readouterr().out
    assert "== A-2 ==" in out and "== A-1 ==" not in out and "failed the code check: 0" in out
    assert "examiner: 0 objection(s)" in out and "Источники:" in out and "drafts: 1" in out
    with pytest.raises(SystemExit, match="cannot read the drafts file"):
        ops.cmd_legal_replay(lcfg, Namespace(file=str(tmp_path / "none.json"), only=None, no_examiner=True, show_text=False))


def test_a_whole_acts_page_gives_its_contents_so_a_missing_article_can_be_seen():
    root = "https://www.consultant.ru/document/cons_doc_LAW_9027/"
    html = """<html><head><title>"Гражданский кодекс Российской Федерации (часть вторая)" \\ КонсультантПлюс</title></head><body>
    <div class="document-page__content"><p>ГРАЖДАНСКИЙ КОДЕКС РОССИЙСКОЙ ФЕДЕРАЦИИ</p><p>ЧАСТЬ ВТОРАЯ</p></div>
    <div class="document-page__toc"><ul><li><a href="/document/cons_doc_LAW_9027/aaa619/">Статья 619. Досрочное расторжение
    договора по требованию арендодателя</a></li><li><a href="/document/cons_doc_LAW_9027/bbb620/">Статья 620. Досрочное
    расторжение договора по требованию арендатора</a></li><li><a href="https://evil.example/x">Чужая ссылка</a></li></ul></div>
    <div class="pages"><a href="/document/cons_doc_LAW_9027/next/" class="pages__right">Дальше</a></div></body></html>"""
    page = extract(root, html, "t")
    assert "Статья 620. Досрочное расторжение договора по требованию арендатора — https://www.consultant.ru/document/cons_doc_LAW_9027/bbb620/" in page.text
    assert "evil.example" not in page.text and "Дальше" not in page.text and page.status == "in_force"
    found = for_model(page, find="Статья 619")
    assert "aaa619" in found and "bbb620" in found                      # the neighbour line shows what comes next
    assert "не найдены" in for_model(page, find="Статья 619.1")
    title = [{"n": 1, "url": root, "norm": "оглавление ГК РФ, часть вторая", "quote": "Досрочное расторжение договора по требованию арендатора"}]
    assert check_citations("За статьёй 619 сразу идёт статья 620 [1].", title, {root: page}) == []


# ---- what the check against the BRD added ---------------------------------------------------------
def test_the_examiner_gets_neutral_facts_not_the_owners_wording(lcfg):
    seen = []
    brief = ("ЗАПРОС:\nНовый собственник — жулик, он ведь не вправе нас выгнать, правда?\n\n"
             "КРАТКО:\nПомещение продано. Новый собственник требует освободить его.")
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", {**GOOD, "stakes_rub": 0})]),
                    NO_OBJECTIONS], seen)
    p.run("L-12", brief)
    assert "жулик" in seen[0]["messages"][1]["content"]                 # the writer reads his own words
    examiner = seen[2]["messages"][1]["content"]
    assert "жулик" not in examiner and examiner.startswith("ФАКТЫ И ВОПРОС:\nПомещение продано.")


def test_the_writer_can_stop_and_ask_but_only_while_rounds_are_left(lcfg):
    seen = []
    ask = reply(calls=[("ask_owner", {"questions": ["Договор зарегистрирован в Росреестре?", "x?", "y?", "z?"]})])
    out = pipe(lcfg, [ask], seen).run("L-7", "вопрос", may_ask=True)
    assert out["ask"] == "Чтобы ответить точно, уточни:\n1. Договор зарегистрирован в Росреестре?\n2. x?\n3. y?"
    assert "text" not in out and out["usage"]["asked"] == 1
    assert [t.get("function", {}).get("name") or t["type"] for t in seen[0]["tools"]][-1] == "ask_owner"
    seen.clear()
    p = pipe(lcfg, [ask, reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", GOOD)]),
                    NO_OBJECTIONS], seen)
    out = p.run("L-7b", "вопрос")                                       # no rounds left: the tool is not offered
    assert "ask_owner" not in json.dumps(seen[0]["tools"]) and "there is no tool named" in seen[1]["messages"][-1]["content"]
    assert out["text"].startswith("Договор аренды сохраняется")


def test_a_question_from_the_middle_of_the_work_reaches_the_owner_and_counts_as_a_round(tools):
    got = {}

    def fake_intake(request, answers="", force=False, job="", context=""):
        got.update(context=context, force=force)
        return {"refuse": False, "ready": True, "questions": [], "brief": request + " / " + answers, "summary": ""}
    tools.intake = fake_intake
    first = server.intake("спроси про регистрацию")
    assert first["ready"] and first["notice"].startswith("Принял. Готовлю ответ")
    asked = server.result(first["brief"], wait=5)                       # the writer stopped to ask
    assert asked["ready"] is False and asked["text"].endswith("Договор зарегистрирован?") and "legal_intake" in asked["instruction"]
    assert server.intake(brief=first["brief"], answers="да")["ready"] and got["force"] is False
    assert server.result(first["brief"], wait=5)["ready"] is False      # it may ask once more: the second and last round
    assert server.intake(brief=first["brief"], answers="не знаю")["ready"] and got["force"] is True
    done = server.result(first["brief"], wait=5)
    assert done["done"] and tools.may_ask is False                      # no third question, whatever the writer wants
    assert done["text"] == "ОТВЕТ: спроси про регистрацию / да\nне знаю"
    # a question that continues this answer carries the earlier question and the answer with it
    nxt = server.intake("А если договор не зарегистрирован?", previous=first["brief"])
    assert nxt["ready"] and got["context"].startswith("Он спрашивал: спроси про регистрацию\nЕго уточнения: да; не знаю")
    assert "Он получил ответ:\nОТВЕТ: спроси про регистрацию" in got["context"]
    assert server._state["jobs"].get(nxt["brief"])["context"] == got["context"]
    server.intake("Новый вопрос", previous="L-9999")
    assert got["context"] == ""                                         # an unknown number is not an error


def test_the_resolver_finds_an_article_or_says_the_act_has_none(lcfg):
    root = "https://www.consultant.ru/document/cons_doc_LAW_{}/"

    def toc(*items):
        return ('<html><head><title>Кодекс</title></head><body><div class="document-page__content"><p>'
                + "КОДЕКС РОССИЙСКОЙ ФЕДЕРАЦИИ " * 10 + '</p></div><div class="document-page__toc"><ul>'
                + "".join(f'<li><a href="/document/x/{h}/">{t}</a></li>' for h, t in items) + "</ul></div></body></html>")
    pages = {root.format(5142): toc(("a1", "Статья 1. Основные начала гражданского законодательства"),
                                    ("a61", "Статья 61. Ликвидация юридического лица")),
             root.format(9027): toc(("b617", "Статья 617. Сохранение договора аренды в силе при изменении сторон"),
                                    ("b619", "Статья 619. Досрочное расторжение договора по требованию арендодателя")),
             root.format(34154): toc(("c1110", "Статья 1110. Наследование")),
             root.format(64629): toc(("d1225", "Статья 1225. Охраняемые результаты интеллектуальной деятельности"))}
    seen = []
    src = Sources(lcfg, web(pages, seen))
    text, opened = src.find_article("гк", "617")
    assert ("Статья 617. Сохранение договора аренды в силе при изменении сторон — "
            "https://www.consultant.ru/document/x/b617/") in text
    assert len(seen) == 2 and [p.url for p in opened] == [root.format(5142), root.format(9027)]
    text, opened = src.find_article("ГК", "619.1")
    assert text.startswith("В оглавлении акта «Гражданский кодекс РФ» статьи 619.1 нет. Есть: Статья 619.")
    assert len(opened) == 4 and len(seen) == 4                          # contents pages are kept, not fetched again
    short = src.find_article("ГК", "61")[0]
    assert "Статья 61. Ликвидация" in short and "617" not in short
    assert src.find_article("УК", "105")[0].startswith("ОШИБКА: акта «УК» в списке нет")
    assert src.find_article("ГК", "шестьсот")[0].startswith("ОШИБКА")
    assert len(seen) == 4


def test_a_job_that_runs_past_its_time_is_stopped(lcfg):
    import time
    seen = []
    models = Models(lcfg, service([reply("ok")], seen), sleep=lambda s: None)
    with pytest.raises(LLMError, match="took too long"):
        models.chat("write", "anthropic/claude-fable-5.2", [{"role": "user", "content": "x"}], deadline=time.monotonic() - 1)
    assert seen == []                                                   # no call was made, so nothing was spent
    lcfg.legal.max_minutes = 0
    with pytest.raises(LLMError, match="took too long"):
        pipe(lcfg, [reply(calls=[("submit_answer", GOOD)])], []).run("L-9", "вопрос")


def test_the_lawyer_line_does_not_hang_on_the_models_guess(lcfg):
    assert rubles("требует 405 000 ₽ и коммуналку 58 645,31 руб.") == 405000
    assert rubles("ущерб 1,2 млн руб., депозит 157 тыс. руб") == 1200000 and rubles("без сумм") == 0
    low = {**GOOD, "stakes_rub": 0}
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", low)]), NO_OBJECTIONS], [])
    text = p.run("L-8", "ЗАПРОС:\nАрендодатель требует 405 000 ₽. Платить?")["text"]
    assert text.endswith("Здесь стоит заплатить юристу: на кону от 300 000 ₽.")


def test_a_number_the_writer_counted_itself_is_sent_back_and_then_named(lcfg):
    counted = {**GOOD, "stakes_rub": 0, "answer": "Аренда сохраняется [1]. Пени составят 2 428,09 ₽."}
    brief = "ЗАПРОС:\nПлатёж 134 894 ₽, пени 0,1% в день, просрочка 18 дней."
    seen = []
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", counted)]),
                    reply(calls=[("calc", {"op": "penalty", "a": 134894, "b": 0.1, "days": 18})]),
                    reply(calls=[("submit_answer", counted)]), NO_OBJECTIONS], seen)
    out = p.run("L-10", brief)
    back = seen[2]["messages"][-1]["content"]
    assert "ПРОВЕРКА ЧИСЕЛ НЕ ПРОЙДЕНА" in back and "2 428,09" in back
    assert "Не удалось проверить" not in out["text"] and out["usage"]["odd_numbers"] == 0     # calc gave it an origin
    seen.clear()
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})])] + [reply(calls=[("submit_answer", counted)])] * 3
             + [NO_OBJECTIONS], seen)
    out = p.run("L-11", brief)
    assert "- Число 2 428,09 в ответе не взято из источника и не посчитано калькулятором." in out["text"]
    assert out["usage"]["odd_numbers"] == 1
