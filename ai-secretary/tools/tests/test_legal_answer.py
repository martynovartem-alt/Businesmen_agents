"""Legal answers end to end, against a stand-in web and a stand-in model service."""
import json
from datetime import datetime

import httpx
import pytest

from secretary_tools.legal import server
from secretary_tools.legal.calc import CalcError, calc
from secretary_tools.legal.checks import check_citations, render
from secretary_tools.legal.jobs import Jobs
from secretary_tools.legal.llm import LLMError, Models
from secretary_tools.legal.mask import Masker
from secretary_tools.legal.pipeline import Pipeline, questions_text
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


def test_the_message_is_built_by_code_and_a_failed_source_never_shows_as_a_source():
    pages = {U617: extract(U617, CONSULTANT, "t")}
    sub = {**GOOD, "answer": "Аренда сохраняется [1]. Залог не возвращается [2].",
           "sources": GOOD["sources"] + [{"n": 2, "url": U617, "norm": "ст. 999", "quote": "выдуманная цитата, которой нет"}]}
    text = render(sub, pages, [{"n": 2, "problem": "цитата источника [2] не найдена на его странице дословно"}],
                  ["Проверяющий считает, что нужна регистрация"], 300000)
    assert "Залог не возвращается [источник не подтверждён]." in text and "[2] ст. 999" not in text
    assert "[1] п. 1 ст. 617 ГК РФ, ред. от 24.06.2025 (с изм. от 09.06.2026)\n" + U617 in text
    for part in ("Исходил из того, что:", "Не удалось проверить:", "Спорные места", "Проверь сам:", "покажи это юристу"):
        assert part in text
    assert "юристу" not in render({**GOOD, "stakes_rub": 1000}, pages, [], [], 300000)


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
    assert "[1] п. 1 ст. 617 ГК РФ, ред. от 24.06.2025 (с изм. от 09.06.2026)" in text and "покажи это юристу" in text
    writer, examiner = seen[0], seen[2]
    assert writer["model"] == "anthropic/claude-fable-5.2" and writer["cache_control"] == {"type": "ephemeral"}
    names = [t.get("function", {}).get("name") or t["type"] for t in writer["tools"]]
    assert names == ["openrouter:web_search", "open_page", "calc", "submit_answer"]
    assert "consultant.ru" in writer["tools"][0]["parameters"]["allowed_domains"]
    assert "[ТЕЛЕФОН-1]" in writer["messages"][1]["content"] and "921" not in json.dumps(seen, ensure_ascii=False)
    assert examiner["model"] == "openai/gpt-6.2-sol" and "cache_control" not in examiner
    assert QUOTE in examiner["messages"][1]["content"]                 # the examiner sees the quote it must test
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
    text = p.run("L-2", "вопрос")["text"]
    assert "[источник не подтверждён]" in text and "Источники:" not in text and "Не удалось проверить:" in text


def test_a_serious_objection_goes_back_to_the_writer_and_a_rebuttal_is_shown(lcfg):
    objection = reply(calls=[("objections", {"items": [
        {"point": "Не сказано, что без регистрации договор не действует против нового собственника", "severity": "major"},
        {"point": "Опечатка", "severity": "minor"}]})])
    settled = {**GOOD, "answer": "Аренда сохраняется [1], если договор зарегистрирован.",
               "rebuttals": ["Регистрация учтена в предположениях"]}
    seen = []
    p = pipe(lcfg, [reply(calls=[("open_page", {"url": U617})]), reply(calls=[("submit_answer", GOOD)]), objection,
                    reply(calls=[("submit_answer", settled)])], seen)
    out = p.run("L-3", "вопрос")
    assert out["text"].startswith("Аренда сохраняется [1], если договор зарегистрирован.")
    assert "Спорные места (проверяющий не согласился):\n- Регистрация учтена в предположениях" in out["text"]
    back = seen[3]["messages"][-1]["content"]
    assert "ВОЗРАЖЕНИЯ ПРОВЕРЯЮЩЕГО" in back and "без регистрации" in back and "Опечатка" not in back
    assert out["usage"]["serious_objections"] == 1 and out["usage"]["objections"] == 2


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
    assert Jobs(lcfg).get(stuck) is None                                # older than keep_days


class FakePipeline:
    def __init__(self):
        self.asked = []

    def intake(self, request, answers="", force=False, job=""):
        self.asked.append((request, answers, force))
        if "НДС" in request:
            return {"refuse": True, "ready": False, "questions": [], "message": "С этим не помогу."}
        if not answers:
            return {"refuse": False, "ready": False, "questions": ["Кто арендатор?"], "brief": ""}
        return {"refuse": False, "ready": True, "questions": [], "brief": request + " / " + answers}

    def run(self, job, brief):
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
    assert server.result(first["brief"])["ok"] is False                 # no answer before his reply
    second = server.intake(brief=first["brief"], answers="ООО")
    assert second["ready"] and second["notice"].startswith("Принял.") and "legal_run" in second["instruction"]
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
    assert "cronjob_manage" in r["instruction"]
    again = server.result(job, wait=0, scheduled=True)                  # the check itself cannot schedule: it waits again
    assert again["done"] is False and "text" not in again and "Call legal_result again" in again["instruction"]
    jobs.save(job, status="done", text="ОТВЕТ")
    assert server.result(job, wait=0, scheduled=True)["text"] == "ОТВЕТ"       # nobody had it yet: the check delivers


def test_after_two_rounds_of_questions_intake_must_go_on(tools):
    first = server.intake("вопрос")
    tools.intake = lambda request, answers="", force=False, job="": (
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
    assert "Залог вернут сразу [источник не подтверждён]." in out["text"] and out["usage"]["calls"] == 1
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
    ops.cmd_legal_jobs(lcfg, Namespace(days=30))
    out = capsys.readouterr().out
    assert "L-0001" in out and "1.42" in out and "64%" in out and "1 of 2" in out and "not picked up yet" in out
    assert "Секретный" not in out                                       # numbers only, never the text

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
