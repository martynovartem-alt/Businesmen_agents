"""Knowledge cards: files only this code writes, and facts only from the owner's own words."""
import sqlite3
import time
from datetime import date

import pytest

from secretary_tools.cards import server, who
from secretary_tools.cards.store import CardError, Vault, parse, redact, similar

OWNER, OPERATOR = "111", "222"
SRC = "со слов: «с Маратом обсудили, аренда зала 60 тысяч»"


@pytest.fixture
def vault(cfg):
    return Vault(cfg)


def shiro(vault, **kw):
    return vault.add_fact("Марат", "аренда зала 60 т.р.", SRC, kind="person",
                          description="партнёр, владелец теннисного клуба", **kw)


# ------------------------------------------------------------------ the store
def test_new_card_is_a_readable_file_in_its_folder(vault):
    r = shiro(vault, aliases=["Маратов"])
    assert r["created"] and r["fact_id"] == "f1"
    text = (vault.root / "Люди" / "Марат.md").read_text(encoding="utf-8")
    assert "# Марат\n\nпартнёр, владелец теннисного клуба\n\n## Факты\n\n- 01.12.2026 · аренда зала 60 т.р. ^f1\n" in text
    assert "    - со слов: «с Маратом обсудили, аренда зала 60 тысяч»" in text and "type: person" in text
    card = parse(text)
    assert card.render() == text and card.aliases == ["Маратов"] and card.created == date(2026, 12, 1)


def test_new_card_needs_to_know_who_it_is(vault):
    with pytest.raises(CardError) as e:
        vault.add_fact("Марат", "цена 90", SRC)
    assert "kind" in str(e.value)
    with pytest.raises(CardError) as e:
        vault.add_fact("Марат", "цена 90", SRC, kind="person")
    assert e.value.ask.startswith("Кто это")
    assert vault.all() == []


def test_facts_are_added_never_rewritten(vault, cfg):
    shiro(vault)
    cfg.set(2026, 12, 5, 9, 0)
    r = vault.add_fact("марат", "готов начать в январе", SRC)
    assert not r["created"] and r["fact_id"] == "f2"
    assert vault.add_fact("Марат", "Готов начать в январе", SRC)["already_there"]
    facts = vault.read("Марат")["facts_list"]
    assert [(f["id"], f["date"]) for f in facts] == [("f1", "01.12.2026"), ("f2", "05.12.2026")]


def test_correction_strikes_the_old_line_and_keeps_it(vault, cfg):
    shiro(vault)
    cfg.set(2026, 12, 3, 9, 0)
    r = vault.correct("Марат", "f1", "аренда зала 50 т.р.", "со слов: «не 60, а 50»")
    assert r["struck"] == "аренда зала 60 т.р." and r["fact_id"] == "f2"
    text = (vault.root / "Люди" / "Марат.md").read_text(encoding="utf-8")
    assert "- ~~01.12.2026 · аренда зала 60 т.р.~~ исправлено 03.12.2026 ^f1" in text
    read = vault.read("Марат")
    assert [f["text"] for f in read["facts_list"]] == ["аренда зала 50 т.р."] and read["corrected_facts"] == 1
    assert parse(text).render() == text
    with pytest.raises(CardError):
        vault.correct("Марат", "f1", "ещё раз", SRC)          # already struck
    assert vault.correct("Марат", "f2", "", SRC)["fact"] == ""  # «уже не актуально»: struck, nothing added


def test_a_name_that_fits_two_cards_is_a_question(vault):
    vault.add_fact("Дима (поставщик)", "возит расходники", SRC, kind="person", description="поставщик", aliases=["Дима"])
    vault.add_fact("Дима (мастер)", "работает на Садовой", SRC, kind="person", description="мастер",
                   aliases=["Дима"], new_card=True)
    with pytest.raises(CardError) as e:
        vault.add_fact("Дима", "просит аванс", SRC)
    assert "«Дима (поставщик)»" in e.value.ask and "«Дима (мастер)»" in e.value.ask


def test_a_look_alike_name_does_not_start_a_second_card(vault):
    vault.add_fact("Лена", "ведёт график", SRC, kind="person", description="администратор")
    with pytest.raises(CardError) as e:
        vault.add_fact("Лене", "уходит в отпуск", SRC, kind="person", description="администратор")
    assert "«Лена»" in e.value.ask and e.value.extra["near"][0]["card"] == "Лена"
    assert len(vault.all()) == 1
    vault.add_fact("Анна Сергеевна", "арендодатель", SRC, kind="person", description="арендодатель", new_card=True)
    assert len(vault.all()) == 2
    assert similar("Марат", "Маратов") and similar("Лена", "лене") and not similar("Саша", "Савва")


def test_find_by_word_stems_and_index(vault):
    shiro(vault)
    vault.add_fact("Теннисный клуб", "корпоратив 12 июня", SRC, kind="company", description="клуб партнёра",
                   links=["Марат", "Нет такой"])
    found = vault.find("теннисном клубе корпоратив")
    assert [c["card"] for c in found] == ["Теннисный клуб"]
    assert found[0]["matching_facts"][0]["text"] == "корпоратив 12 июня · [[Марат]]"
    assert [c["card"] for c in vault.find("марат")] == ["Марат", "Теннисный клуб"]     # the card itself first
    assert vault.find("поставка") == [] and vault.find("") == []
    assert {c["card"] for c in vault.index()} == {"Марат", "Теннисный клуб"}
    vault.add_fact("Лена", "знает Марат", SRC, kind="person", description="подруга Марат, администратор")
    assert vault.find("марат")[0]["card"] == "Марат"                   # a hit in the name outranks one in the text


def test_rename_keeps_the_old_name_and_links_follow(vault):
    vault.add_fact("Марад", "партнёр", SRC, kind="person", description="партнёр")
    vault.add_fact("Фестиваль 14 июня", "призы даёт партнёр", SRC, kind="matter", description="теннисный турнир", links=["Марад"])
    r = vault.describe("Марад", new_title="Марат", add_names=["Маратов"], description="партнёр, теннисный клуб")
    assert r["card"] == "Марат" and r["other_names"] == ["Маратов", "Марад"]
    assert not (vault.root / "Люди" / "Марад.md").exists()
    assert vault.read("Фестиваль 14 июня")["facts_list"][0]["text"] == "призы даёт партнёр · [[Марат]]"
    assert vault.one("Марад").title == "Марат"                      # the old name still finds the card


def test_text_is_made_safe_before_it_is_written(vault):
    r = vault.add_fact("Лена", "новый телефон +7 921 123-45-67,\nпочта anya@mail.ru ~~x~~ [[y]] ^f9",
                       "со слов: «…»", kind="person", description="администратор")
    assert r["fact"] == "новый телефон [телефон скрыт], почта [почта скрыта] x y f9"
    assert redact("паспорт серии 40 12 345678") == "паспорт серии [паспорт скрыт]"
    with pytest.raises(CardError):
        vault.add_fact("Лена", "а" * 600, SRC)
    vault.add_fact("../../etc/passwd", "x", SRC, kind="matter", description="проверка")
    assert [p.name for p in (vault.root / "Дела").iterdir()] == ["etc passwd.md"]
    vault.add_fact("SMM: условия", "первый", SRC, kind="matter", description="условия работы")
    vault.add_fact("SMM: условия", "второй", SRC)                    # the name as given finds the cleaned card
    assert [f["text"] for f in vault.read("smm условия")["facts_list"]] == ["первый", "второй"]


def test_a_damaged_file_does_not_hide_the_other_cards(vault):
    shiro(vault)
    (vault.root / "Люди" / "Мусор.md").write_text("не карточка", encoding="utf-8")
    assert [c.title for c in vault.all()] == ["Марат"]
    assert vault.unreadable[0][0] == "Люди/Мусор.md"


# ------------------------------------------------------------------ whose words
@pytest.fixture
def chats(tmp_path, monkeypatch):
    """A stand-in for Hermes' message store, with the two columns the check reads."""
    home = tmp_path / "hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("TELEGRAM_HOME_CHANNEL", OWNER)
    db = sqlite3.connect(home / "state.db")
    db.executescript("CREATE TABLE sessions(id TEXT PRIMARY KEY, source TEXT, user_id TEXT);"
                     "CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, "
                     "content TEXT, timestamp REAL);")
    for sid, source, uid in (("s-owner", "telegram", OWNER), ("s-op", "telegram", OPERATOR), ("s-cron", "cron", None)):
        db.execute("INSERT INTO sessions VALUES (?,?,?)", (sid, source, uid))
    db.commit()

    def say(session, text, ago_min=0, role="user"):
        db.execute("INSERT INTO messages(session_id, role, content, timestamp) VALUES (?,?,?,?)",
                   (session, role, text, time.time() - ago_min * 60))
        db.commit()
    return say


def test_whose_words(chats, cfg):
    chats("s-owner", '"С Маратом обсудили — аренда зала 60 тысяч, начнём в январе"')      # a voice note, in quotes
    chats("s-op", "проверка: с Леной договорились на 50 тысяч")
    chats("s-cron", "Собери утренний план и запиши: с Димой договорились на 10 тысяч")
    chats("s-owner", "Записал в карточку: с Петей договорились", role="assistant")
    chats("s-owner", "со Славой договорились на 70 тысяч", ago_min=400)
    assert who.said_by(cfg, "с Маратом обсудили, аренда зала 60 тысяч") == "owner"
    assert who.said_by(cfg, "с Леной договорились на 50 тысяч") == "other"
    assert who.said_by(cfg, "с Димой договорились на 10 тысяч") == "other"           # a scheduled run is not him
    assert who.said_by(cfg, "с Петей договорились") == "nobody"                      # the assistant's words are not his
    assert who.said_by(cfg, "со Славой договорились на 70 тысяч") == "nobody"        # too long ago
    assert who.said_by(cfg, "Марат согласился на девяносто") == "nobody"              # a paraphrase
    assert who.said_by(cfg, "90") == "nobody"


def test_no_owner_id_or_no_store_means_no_writes(chats, cfg, monkeypatch, tmp_path):
    chats("s-owner", "с Маратом обсудили цену")
    monkeypatch.delenv("TELEGRAM_HOME_CHANNEL")
    assert who.said_by(cfg, "с Маратом обсудили цену") == "unknown"
    monkeypatch.setenv("SECRETARY_OWNER_ID", OWNER)
    assert who.said_by(cfg, "с Маратом обсудили цену") == "owner"
    assert who.said_by(cfg, "с Маратом обсудили цену", db_path=tmp_path / "нет.db") == "unknown"


# ------------------------------------------------------------------ the tools
@pytest.fixture
def tools(chats, cfg, monkeypatch):
    monkeypatch.setattr(server, "_vault", Vault(cfg))
    return chats, server._vault


def test_fact_from_the_owner_is_written(tools):
    say, vault = tools
    say("s-owner", "с Маратом обсудили, аренда зала 60 тысяч, ответ даст в пятницу")
    out = server.card_add_fact("Марат", "аренда зала 60 т.р., ответ даст", "с Маратом обсудили, аренда зала 60 тысяч",
                               kind="person", about="партнёр, теннисный клуб", when="в пятницу")
    assert out["ok"] and out["created"]
    assert out["text"] == ("Завёл карточку «Марат» (человек): партнёр, теннисный клуб. Записал: "
                           "аренда зала 60 т.р., ответ даст (дата: пт 04.12)")
    assert "со слов: «с Маратом обсудили, аренда зала 60 тысяч»" in (vault.root / "Люди" / "Марат.md").read_text(encoding="utf-8")
    assert server.card_find("аренда")["cards"][0]["card"] == "Марат"
    assert server.card_read("Марат")["facts_list"][0]["id"] == "f1"


def test_operator_chat_and_paraphrase_write_nothing(tools):
    say, vault = tools
    say("s-op", "тест: с Маратом договорились на 90 тысяч")
    out = server.card_add_fact("Марат", "цена 90 т.р.", "с Маратом договорились на 90 тысяч", kind="person", about="партнёр")
    assert out["ok"] and out["test_chat"] and out["written"] is False
    assert out["text"] == "Тестовый чат: в карточки ничего не записано." and out["would_write"]["card"] == "Марат"
    out = server.card_add_fact("Марат", "цена 90 т.р.", "Марат назвал цену девяносто", kind="person", about="партнёр")
    assert out["ok"] is False and "exact words" in out["instruction"]
    assert vault.all() == []
    for call in (lambda: server.card_correct("Марат", "f1", "с Маратом договорились на 90 тысяч", "80"),
                 lambda: server.card_describe("Марат", "с Маратом договорились на 90 тысяч", about="другой")):
        assert call()["written"] is False


def test_questions_come_back_as_ask_him(tools):
    say, vault = tools
    say("s-owner", "Марат просит 60 тысяч за зал")
    out = server.card_add_fact("Марат", "просит 60 т.р. за зал", "Марат просит 60 тысяч за зал", kind="person")
    assert out["ok"] is False and out["ask_him"].startswith("Кто это")
    assert server.card_read("Марат")["ok"] is False
    found = server.card_find("Марат")
    assert found["found"] == 0 and found["index"] == []


def test_correct_and_describe_through_the_tools(tools):
    say, vault = tools
    say("s-owner", "Марат просит 60 тысяч за зал")
    server.card_add_fact("Марат", "просит 60 т.р. за зал", "Марат просит 60 тысяч за зал", kind="person", about="партнёр")
    say("s-owner", "нет, не 60, а 50 тысяч. И он Маратов, владелец клуба")
    out = server.card_correct("Марат", "f1", "не 60, а 50 тысяч", "просит 50 т.р. за зал")
    assert out["text"] == "Исправил в карточке «Марат»: было «просит 60 т.р. за зал», стало «просит 50 т.р. за зал»."
    out = server.card_describe("Марат", "он Маратов, владелец клуба", about="партнёр, владелец клуба", other_names=["Маратов"])
    assert out["ok"] and out["other_names"] == ["Маратов"]
    assert server.card_find("Маратов")["cards"][0]["card"] == "Марат"


# ------------------------------------------------------------------ the operator's commands
def test_live_config_patch_is_safe_to_repeat():
    import importlib.util
    from pathlib import Path
    root = Path(__file__).parents[2]
    spec = importlib.util.spec_from_file_location("live_config_cards", root / "scripts" / "live_config_cards.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    old = ("platform_toolsets:\n  telegram: [mcp-tasks, mcp-legal, memory, skills, cronjob]\n  cron: [mcp-tasks]\n"
           "mcp_servers:\n  tasks:\n    command: /usr/local/bin/secretary-tasks-mcp\n")
    new, done = mod.patch(old)
    assert len(done) == 2 and "telegram: [mcp-tasks, mcp-legal, memory, skills, cronjob, mcp-cards]" in new
    assert new.index("mcp_servers:\n  # Knowledge cards") < new.index("  cards:\n") < new.index("  tasks:\n")
    assert "cron: [mcp-tasks]\n" in new                           # scheduled runs get no card tools
    assert mod.patch(new) == (new, [])
    import yaml
    parsed = yaml.safe_load(new)
    assert parsed["mcp_servers"]["cards"]["timeout"] == 30 and "mcp-cards" in parsed["platform_toolsets"]["telegram"]
    shipped = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    assert shipped["mcp_servers"]["cards"] == parsed["mcp_servers"]["cards"]
    assert "mcp-cards" in shipped["platform_toolsets"]["telegram"] and "mcp-cards" not in shipped["platform_toolsets"]["cron"]


def test_import_of_reviewed_cards(cfg, tmp_path, capsys):
    import argparse, json
    from secretary_tools import ops
    f = tmp_path / "starter.json"
    f.write_text(json.dumps({"cards": [
        {"title": "Марат", "kind": "person", "about": "партнёр", "other_names": ["Маратов"],
         "facts": [{"date": "2026-11-30", "text": "ведёт теннисный клуб", "source": "источник: переписка 30.11.2026"},
                   {"date": "2026-12-01", "text": "готовит призы", "links": ["Фестиваль 14 июня"]}]},
        {"title": "Фестиваль 14 июня", "kind": "matter", "about": "теннисный турнир",
         "facts": [{"date": "2026-12-05", "text": "призы от партнёра", "links": ["Марат"]}]},
        {"title": "Костя", "kind": "person", "about": "кто он — уточнить у владельца", "facts": []}]}, ensure_ascii=False), encoding="utf-8")
    ops.cmd_cards_import(cfg, argparse.Namespace(file=str(f), dry_run=True))
    assert Vault(cfg).all() == [] and "NEW" in capsys.readouterr().out
    ops.cmd_cards_import(cfg, argparse.Namespace(file=str(f), dry_run=False))
    ops.cmd_cards_import(cfg, argparse.Namespace(file=str(f), dry_run=False))         # twice: nothing doubles
    v = Vault(cfg)
    assert "cards created: 0, facts added: 0, skipped: 3" in capsys.readouterr().out
    assert v.read("Костя")["facts_list"] == [] and v.read("Костя")["about"] == "кто он — уточнить у владельца"
    assert v.read("Маратов")["facts_list"] == [{"id": "f1", "date": "30.11.2026", "text": "ведёт теннисный клуб"},
                                               {"id": "f2", "date": "01.12.2026", "text": "готовит призы · [[Фестиваль 14 июня]]"}]
    assert v.read("Фестиваль 14 июня")["facts_list"][0]["text"] == "призы от партнёра · [[Марат]]"
    ops.cmd_cards(cfg, argparse.Namespace(show=None))
    assert "Фестиваль 14 июня" in capsys.readouterr().out


def test_cards_check_names_what_is_missing(chats, cfg, capsys, monkeypatch):
    import argparse
    from secretary_tools import ops
    with pytest.raises(SystemExit):
        ops.cmd_cards_check(cfg, argparse.Namespace())
    assert "none found under this ID" in capsys.readouterr().out
    chats("s-owner", "привет")
    ops.cmd_cards_check(cfg, argparse.Namespace())
    out = capsys.readouterr().out
    assert "RESULT: facts the owner states can be written" in out and OWNER not in out


# ------------------------------------------------------------------ questions that wait for the owner
@pytest.fixture
def asking(tools):
    say, vault = tools
    q = server.questions()
    q.add("Кто такой Марат? Одной строкой.", "Марат")
    q.add("Кто такой Костя?", "Костя")
    q.add("Поставка, про которую ты писал 28 ноября, это для склада на Садовой?", "Склад на Садовой", on_yes=[
        {"card": "Склад на Садовой", "kind": "matter", "about": "склад на Садовой", "date": "2026-11-28",
         "text": "поставка стеллажей: 12 штук, привезут до конца месяца", "links": ["Марат"]}])
    q.add("Как называется клуб партнёра?", "Теннисный клуб")
    return say, vault, q


def test_questions_come_three_at_a_time_and_only_the_owner_moves_the_line(asking):
    say, vault, q = asking
    assert q.add("Кто такой Костя?") is None and q.open_count() == 4          # the same question is not queued twice
    say("s-op", "давай вопросы")
    out = server.card_questions("давай вопросы")
    assert out["test_chat"] and [x["question_id"] for x in out["questions"]] == [1, 2, 3] and out["left_after_these"] == 1
    assert all(r["asked_at"] is None for r in q.all())                         # a test chat does not mark them asked
    say("s-owner", "ну давай вопросы")
    out = server.card_questions("давай вопросы")
    assert "test_chat" not in out and [x["question"] for x in out["questions"]][0] == "Кто такой Марат? Одной строкой."
    assert [bool(r["asked_at"]) for r in q.all()] == [True, True, True, False]


def test_yes_writes_the_facts_that_were_held_back(asking, cfg):
    say, vault, q = asking
    vault.add_fact("Марат", "партнёр", SRC, kind="person", description="партнёр")
    say("s-owner", "да, это для склада на Садовой")
    out = server.card_answer(3, "yes", "да, это для склада на Садовой")
    assert out["ok"] and out["left"] == 3
    assert out["text"] == "Записал: «Склад на Садовой» — поставка стеллажей: 12 штук, привезут до конца месяца"
    text = (vault.root / "Дела" / "Склад на Садовой.md").read_text(encoding="utf-8")
    assert "- 28.11.2026 · поставка стеллажей: 12 штук, привезут до конца месяца · [[Марат]] ^f1" in text
    assert "подтвердил 01.12.2026: «да, это для склада на Садовой»" in text
    assert server.card_answer(3, "yes", "да, это для склада на Садовой")["ok"] is False        # already closed


def test_no_later_drop_and_an_open_answer(asking):
    say, vault, q = asking
    say("s-owner", "Марат это мой партнёр по складу. Про Костю потом. Про поставку нет, это другое. Клуб не важно как называется")
    out = server.card_answer(1, "answered", "Марат это мой партнёр по складу")
    assert out["ok"] and out["text"] == "" and out["written"] == []
    assert server.card_answer(2, "later", "Про Костю потом")["text"] == "Хорошо, спрошу в другой раз."
    out = server.card_answer(3, "no", "Про поставку нет, это другое")
    assert out["text"] == "Понял, нет. Не записываю." and not (vault.root / "Дела" / "Склад на Садовой.md").exists()
    assert server.card_answer(4, "drop", "Клуб не важно как называется")["left"] == 1
    rows = {r["id"]: r for r in q.all()}
    assert (rows[1]["status"], rows[1]["answer"]) == ("answered", "Марат это мой партнёр по складу")
    assert (rows[2]["status"], rows[3]["verdict"], rows[4]["status"]) == ("open", "no", "dropped")
    assert [x["question_id"] for x in q.next(False)] == [2]                     # only the «later» one is left
    assert server.card_answer(9, "yes", "Про Костю потом")["ok"] is False


def test_answers_from_a_test_chat_are_not_kept(asking):
    say, vault, q = asking
    say("s-op", "да, это для склада")
    out = server.card_answer(3, "yes", "да, это для склада")
    assert out["test_chat"] and out["written"] is False
    assert q.open_count() == 4 and not (vault.root / "Дела" / "Склад на Садовой.md").exists()


def test_the_offer_comes_once_a_day_after_a_write_from_the_owner(asking, cfg):
    say, vault, q = asking
    say("s-owner", "Лена теперь ведёт график, она администратор")
    out = server.card_add_fact("Лена", "ведёт график", "Лена теперь ведёт график", kind="person", about="администратор")
    assert out["questions_waiting"] == 4 and "Задать сейчас" in out["offer"]
    say("s-owner", "Лена уходит в отпуск с пятого")
    assert "offer" not in server.card_add_fact("Лена", "уходит в отпуск с пятого", "Лена уходит в отпуск с пятого")
    cfg.set(2026, 12, 2, 9, 0)
    say("s-owner", "Лена вернётся двадцатого")
    assert "offer" in server.card_add_fact("Лена", "вернётся двадцатого", "Лена вернётся двадцатого")
    assert q.drop_all() == 4
    cfg.set(2026, 12, 3, 9, 0)
    say("s-owner", "Лена теперь старший администратор")
    assert "offer" not in server.card_add_fact("Лена", "стала старшим администратором", "Лена теперь старший администратор")


def test_operator_queues_questions_and_reads_the_answers(tools, cfg, tmp_path, capsys):
    import argparse, json
    from secretary_tools import ops
    say, vault = tools
    f = tmp_path / "q.json"
    f.write_text(json.dumps({"questions": [
        {"text": "Кто такой Марат?", "card": "Марат"},
        {"text": "Это про склад?", "on_yes": [{"card": "Склад", "kind": "matter", "about": "склад", "date": "2026-11-28", "text": "поставка 12 стеллажей"}]},
        {"text": "плохой", "on_yes": [{"card": "", "text": ""}]}]}, ensure_ascii=False), encoding="utf-8")
    ops.cmd_cards_ask(cfg, argparse.Namespace(file=str(f), dry_run=True))
    assert "[on yes: 1 prepared facts]" in capsys.readouterr().out
    ops.cmd_cards_ask(cfg, argparse.Namespace(file=str(f), dry_run=False))
    ops.cmd_cards_ask(cfg, argparse.Namespace(file=str(f), dry_run=False))             # twice: nothing doubles
    out = capsys.readouterr().out
    assert "questions added: 2; waiting for the owner now: 2" in out and "questions added: 0; waiting for the owner now: 2" in out
    assert out.count("SKIPPED") == 2
    say("s-owner", "да, про склад")
    assert server.card_answer(2, "yes", "да, про склад")["ok"]
    ops.cmd_cards_questions(cfg, argparse.Namespace())
    out = capsys.readouterr().out
    assert "[not asked yet] Кто такой Марат?" in out and "yes: «да, про склад»" in out
