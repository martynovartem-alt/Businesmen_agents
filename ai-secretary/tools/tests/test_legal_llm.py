"""Legal support, the model service: what is sent, how tools are run, what is logged, when it stops."""
import json

import httpx
import pytest

from secretary_tools.legal.llm import LLMError, Models, Tool

WRITER, EXAMINER = "anthropic/claude-fable-5.2", "openai/gpt-6.2-sol"


def answer(text="", tool_calls=None, cost=0.01, cached=0, written=0, **more):
    msg = {"role": "assistant", "content": text, **more}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return 200, {"choices": [{"message": msg}],
                 "usage": {"prompt_tokens": 1000, "completion_tokens": 200, "cost": cost,
                           "prompt_tokens_details": {"cached_tokens": cached, "cache_write_tokens": written}}}


def call(name, args, call_id="call_1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def service(replies, seen):
    """A stand-in for the model service: records each request and answers from `replies` in turn."""
    def handle(request):
        seen.append(json.loads(request.content))
        seen[-1]["_auth"] = request.headers.get("authorization")
        status, body = replies[min(len(seen) - 1, len(replies) - 1)]
        return httpx.Response(status, json=body)
    return httpx.Client(transport=httpx.MockTransport(handle))


@pytest.fixture
def make(cfg, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    seen, waits = [], []
    return (lambda replies: Models(cfg, service(replies, seen), sleep=waits.append)), seen, waits, cfg


OPEN_PAGE = Tool("open_page", "Open a page.", {"type": "object", "properties": {"url": {"type": "string"}}},
                 lambda a: "ТЕКСТ СТАТЬИ 617 по адресу " + a["url"])


def test_a_request_asks_for_no_storage_and_caches_only_for_the_anthropic_model(make):
    new, seen, _, cfg = make
    m = new([answer("ответ")])
    r = m.chat("draft", WRITER, [{"role": "user", "content": "вопрос"}], search_sites=["consultant.ru"],
               tools=[OPEN_PAGE])
    assert r.text == "ответ" and seen[0]["_auth"] == "Bearer sk-or-test"
    assert seen[0]["provider"] == {"data_collection": "deny"}
    assert seen[0]["cache_control"] == {"type": "ephemeral"}
    search, own = seen[0]["tools"]
    assert search == {"type": "openrouter:web_search",
                      "parameters": {"engine": "exa", "allowed_domains": ["consultant.ru"], "max_results": 5}}
    assert own["function"]["name"] == "open_page"
    m.chat("examine", EXAMINER, [{"role": "user", "content": "черновик"}])
    assert "cache_control" not in seen[1] and "tools" not in seen[1]
    cfg.legal.prompt_caching = False
    m.chat("draft", WRITER, [{"role": "user", "content": "вопрос"}])
    assert "cache_control" not in seen[2]


def test_the_tool_loop_runs_our_tool_and_hands_the_models_turn_back_unchanged(make):
    new, seen, _, _ = make
    first = answer("", [call("open_page", {"url": "https://www.consultant.ru/a"})],
                   reasoning_details=[{"type": "reasoning.text", "text": "думаю"}],
                   annotations=[{"type": "url_citation", "url_citation": {"url": "https://www.consultant.ru/a"}}])
    messages = [{"role": "user", "content": "что говорит статья 617?"}]
    r = new([first, answer("Статья 617 говорит...")]).chat("research", WRITER, messages, tools=[OPEN_PAGE])
    assert r.text == "Статья 617 говорит..." and r.calls == 2 and r.cited == ["https://www.consultant.ru/a"]
    sent_back = seen[1]["messages"]
    assert sent_back[1]["role"] == "assistant" and sent_back[1]["tool_calls"][0]["id"] == "call_1"
    assert sent_back[1]["reasoning_details"] == [{"type": "reasoning.text", "text": "думаю"}]
    assert "annotations" not in sent_back[1]
    assert sent_back[2] == {"role": "tool", "tool_call_id": "call_1",
                            "content": "ТЕКСТ СТАТЬИ 617 по адресу https://www.consultant.ru/a"}
    assert messages[-1] == {"role": "assistant", "content": "Статья 617 говорит..."}   # the caller can go on


def test_a_failing_tool_or_an_unknown_one_is_told_to_the_model_and_the_job_goes_on(make):
    new, seen, _, _ = make

    def boom(_args):
        raise RuntimeError("сайт не ответил")
    broken = Tool("open_page", "x", {"type": "object"}, boom)
    replies = [answer("", [call("open_page", {"url": "u"}, "c1"), call("delete_everything", {}, "c2"),
                           {"id": "c3", "function": {"name": "open_page", "arguments": "not json"}}]),
               answer("готово")]
    assert new(replies).chat("research", WRITER, [{"role": "user", "content": "q"}], tools=[broken]).text == "готово"
    results = [m["content"] for m in seen[1]["messages"] if m["role"] == "tool"]
    assert results[0].startswith("error: the tool failed (RuntimeError")
    assert results[1] == "error: there is no tool named 'delete_everything'"
    assert results[2].startswith("error: the arguments could not be read")


def test_every_call_is_logged_with_counts_and_cost_and_never_with_text(make, cfg):
    new, _, _, _ = make
    m = new([answer("", [call("open_page", {"url": "u"})], cost=0.20, cached=0, written=900),
             answer("секретный текст ответа", cost=0.05, cached=900)])
    r = m.chat("draft", WRITER, [{"role": "user", "content": "секретный вопрос"}], tools=[OPEN_PAGE], job="J-1")
    assert (r.prompt_tokens, r.completion_tokens, r.cached_tokens, r.cache_write_tokens) == (2000, 400, 900, 900)
    assert r.cost_usd == pytest.approx(0.25)
    s = m.spend()
    assert s["calls"] == 2 and s["jobs"] == 1 and s["cost_usd"] == 0.25 and s["cached_share_of_input"] == 0.45
    assert "секретн" not in (cfg.data_dir / "legal.db").read_bytes().decode("utf-8", "ignore")


def test_the_daily_limit_stops_the_next_call_before_it_is_sent(make):
    new, seen, _, cfg = make
    cfg.legal.daily_limit_usd = 0.30
    m = new([answer("раз", cost=0.20), answer("два", cost=0.20), answer("три")])
    m.chat("draft", WRITER, [{"role": "user", "content": "1"}])
    m.chat("draft", WRITER, [{"role": "user", "content": "2"}])        # 0.20 spent: still under the limit
    with pytest.raises(LLMError, match="limit for legal work"):
        m.chat("draft", WRITER, [{"role": "user", "content": "3"}])
    assert len(seen) == 2


def test_a_call_without_a_reported_cost_still_counts_toward_the_limit(make):
    new, _, _, _ = make
    status, body = answer("ответ")
    del body["usage"]["cost"]
    r = new([(status, body)]).chat("draft", WRITER, [{"role": "user", "content": "q"}])
    assert r.cost_usd == pytest.approx(1000 * 10e-6 + 200 * 50e-6)


def test_a_busy_service_is_tried_again_and_a_refusal_is_not(make):
    new, seen, waits, _ = make
    assert new([(503, {"error": "busy"}), answer("ответ")]).chat("d", WRITER, [{"role": "user", "content": "q"}]).text == "ответ"
    assert waits == [2] and len(seen) == 2
    seen.clear()
    with pytest.raises(LLMError, match="HTTP 400: bad tools"):
        new([(400, {"error": {"message": "bad tools"}})]).chat("d", WRITER, [{"role": "user", "content": "q"}])
    assert len(seen) == 1


def test_no_key_an_empty_answer_and_an_endless_tool_loop_all_fail_closed(make, monkeypatch):
    new, seen, _, _ = make
    with pytest.raises(LLMError, match="empty answer"):
        new([answer("   ")]).chat("d", WRITER, [{"role": "user", "content": "q"}])
    loop = [answer("", [call("open_page", {"url": "u"})])]
    with pytest.raises(LLMError, match="did not finish within 3 rounds"):
        new(loop).chat("d", WRITER, [{"role": "user", "content": "q"}], tools=[OPEN_PAGE], max_rounds=3)
    seen.clear()
    monkeypatch.delenv("OPENROUTER_API_KEY")
    with pytest.raises(LLMError, match="key is not available"):
        new([answer("x")]).chat("d", WRITER, [{"role": "user", "content": "q"}])
    assert seen == []
