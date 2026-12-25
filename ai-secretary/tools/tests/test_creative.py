"""Creative sessions: the writing model gets the brief only, and every failure returns no text."""
import json

import httpx
import pytest

from secretary_tools.creative.writer import Writer


def service(answers, seen, takes_temperature=True):
    """A stand-in for the model service: records each request and replies from `answers` in turn."""
    def handle(request):
        if request.method == "GET":       # the model list
            params = ["max_tokens"] + (["temperature"] if takes_temperature else [])
            return httpx.Response(200, json={"data": [{"id": "anthropic/claude-opus-5.5", "supported_parameters": params}]})
        seen.append(json.loads(request.content))
        seen[-1]["_auth"] = request.headers.get("authorization")
        status, text = answers[min(len(seen) - 1, len(answers) - 1)]
        body = {"choices": [{"message": {"content": text}}],
                "usage": {"prompt_tokens": 700, "completion_tokens": 1700, "cost": 0.037}}
        return httpx.Response(status, json=body if status == 200 else {"error": "x"})
    return httpx.Client(transport=httpx.MockTransport(handle))


@pytest.fixture
def make(cfg, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    seen = []
    return (lambda answers: Writer(cfg, service(answers, seen))), seen, cfg


def test_each_step_sends_only_the_brief_with_its_own_temperature(make):
    new, seen, cfg = make
    w = new([(200, "шесть идей")])
    r = w.draft("options", "Придумай лигу по волейболу", answers="для команды, 40 человек")
    assert r["ok"] and r["text"] == "шесть идей" and r["model"] == "anthropic/claude-opus-5.5"
    w.draft("develop", "Придумай лигу по волейболу", chosen="Идея 3")
    w.draft("critique", "Придумай лигу по волейболу", material="Готовый текст")
    assert [s["temperature"] for s in seen] == [1.0, 0.8, 0.3]
    assert all(s["model"] == "anthropic/claude-opus-5.5" and "tools" not in s for s in seen)
    assert seen[0]["_auth"] == "Bearer sk-or-test"
    assert seen[0]["messages"][1]["content"] == ("ЗАДАЧА:\nПридумай лигу по волейболу\n\n"
                                                 "ОТВЕТЫ ЗАКАЗЧИКА НА ВОПРОСЫ:\nдля команды, 40 человек")
    assert "ВЫБРАННАЯ ИДЕЯ:\nИдея 3" in seen[1]["messages"][1]["content"]
    assert "ТЕКСТ НА ПРОВЕРКУ:\nГотовый текст" in seen[2]["messages"][1]["content"]
    assert w.spend() == {"days": 30, "calls": 3, "prompt_tokens": 2100, "completion_tokens": 5100, "cost_usd": 0.111}


def test_model_listed_without_temperature_is_never_sent_one(cfg, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    seen = []
    r = Writer(cfg, service([(200, "текст")], seen, takes_temperature=False)).draft("options", "задача", answers="для команды")
    assert r["ok"] and r["temperature_applied"] is False and "temperature" not in seen[0] and len(seen) == 1


def test_model_that_refuses_a_temperature_is_asked_again_without_it(make):
    new, seen, _ = make
    r = new([(400, ""), (200, "текст")]).draft("options", "задача", answers="для команды")
    assert r["ok"] and r["temperature_applied"] is False
    assert "temperature" in seen[0] and "temperature" not in seen[1]


@pytest.mark.parametrize("answers, args, why", [
    ([(500, "")], ("options", "задача", "", "", "для команды"), "HTTP 500"),
    ([(200, "   ")], ("options", "задача", "", "", "для команды"), "empty answer"),
    ([(200, "x")], ("options", "  "), "brief is empty"),
    ([(200, "x")], ("develop", "задача"), "'chosen' is empty"),
    ([(200, "x")], ("critique", "задача"), "'material' is empty"),
    ([(200, "x")], ("rewrite", "задача"), "step must be one of"),
    ([(200, "x")], ("options", "я" * 4001), "too long"),
])
def test_failures_return_no_text(make, answers, args, why):
    new, _, _ = make
    r = new(answers).draft(*args)
    assert r["ok"] is False and why in r["reason"] and "text" not in r
    assert "Do not write the ideas" in r["instruction"]


def test_ideas_are_refused_until_the_owner_has_answered_a_question(make):
    new, seen, _ = make
    w = new([(200, "шесть идей")])
    r = w.draft("options", "придумай корпоратив")
    assert r["ok"] is False and "no question was asked" in r["reason"] and "text" not in r
    assert "Ask him now" in r["instruction"] and seen == []          # the writing model was not called
    assert w.draft("options", "придумай корпоратив", answers="просто накидай, без вопросов")["ok"]
    assert w.spend()["calls"] == 1                                     # the refused call did not use up the limit


def test_no_key_and_daily_limit(make, monkeypatch):
    new, seen, cfg = make
    cfg.creative.daily_limit = 2
    w = new([(200, "текст")])
    assert w.draft("options", "задача", answers="для команды")["requests_left_today"] == 1
    assert w.draft("options", "задача", answers="для команды")["ok"]
    over = w.draft("options", "задача", answers="для команды")
    assert over["ok"] is False and "limit" in over["reason"] and len(seen) == 2      # the third call was never sent
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert "key is not available" in Writer(cfg, service([(200, "x")], [])).draft("critique", "з", material="т")["reason"]


def test_settings_come_from_client_yaml(tmp_path, monkeypatch):
    from secretary_tools.config import load_config
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    p = tmp_path / "client.yaml"
    p.write_text("creative:\n  model: openai/gpt-6.2-sol\n  temperature: {options: 1.2}\n  daily_limit: 5\n", encoding="utf-8")
    c = load_config(p).creative
    assert (c.model, c.temperature, c.daily_limit) == ("openai/gpt-6.2-sol", {"options": 1.2, "develop": 0.8, "critique": 0.3}, 5)


def test_creative_server_has_one_tool(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    import asyncio
    from secretary_tools.creative.server import mcp
    assert [t.name for t in asyncio.run(mcp.list_tools())] == ["creative_draft", "write_text", "style_remember", "style_show"]
