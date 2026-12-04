"""The model service for legal support: the one place that talks to OpenRouter.

  - Every request asks for providers that do not keep the text (`provider.data_collection: deny`).
  - Prompt caching: an Anthropic model gets the top-level `cache_control` field, so the part of a
    prompt that repeats from call to call (instructions, the owner's documents, norms opened so far)
    is paid in full once and re-read at a tenth of the price. The caller keeps that part first and
    in the same order.
  - Tools: `chat()` runs the tool loop. Web search runs on the service's side, limited to the
    allow-list. Our own tools are plain Python functions that the caller passes in.
  - Spend: every call is logged with its token counts and the cost the service reported, never with
    any text. A daily limit in dollars stops further calls.
  - Fail closed: no key, a refused request, the limit reached or a loop that does not end raises
    LLMError, and the caller returns no text to the owner.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Callable

from ..config import ClientConfig, env

log = logging.getLogger(__name__)
URL = "https://openrouter.ai/api/v1/chat/completions"
RETRY_STATUS = {429, 500, 502, 503, 504}
RETRY_WAITS = (2, 6)            # seconds before the second and the third attempt
# Used only when the service reports no cost: priced above every model in use, so the limit errs early.
FALLBACK_PRICE = {"in": 10e-6, "out": 50e-6}


class LLMError(Exception):
    """The model could not be used. The message is plain enough to pass on to the operator."""


class Final(str):
    """A tool result that also ends the step: the model has handed in its work."""


@dataclass
class Tool:
    """One tool of ours: what the model sees, and the function that does the work."""
    name: str
    description: str
    parameters: dict
    run: Callable[[dict], str]          # returning Final(...) ends the step with that text

    def schema(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": self.parameters}}


@dataclass
class Reply:
    text: str
    cited: list[str] = field(default_factory=list)      # pages the search cited
    calls: int = 0                                      # model calls this took
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0                              # input read from the cache
    cache_write_tokens: int = 0
    cost_usd: float = 0.0


class Models:
    def __init__(self, cfg: ClientConfig, http=None, sleep: Callable[[float], None] = time.sleep):
        self.cfg = cfg
        self._http = http
        self._sleep = sleep
        self._db_path = cfg.data_dir / "legal.db"
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS calls(
                at TEXT NOT NULL, day TEXT NOT NULL, job TEXT NOT NULL, role TEXT NOT NULL, model TEXT NOT NULL,
                prompt_tokens INTEGER, completion_tokens INTEGER, cached_tokens INTEGER,
                cache_write_tokens INTEGER, cost_usd REAL)""")

    # A connection per use: jobs run in background threads, and a connection must not cross threads.
    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_path, timeout=15, isolation_level=None)

    def _client(self):
        if self._http is None:
            import httpx
            self._http = httpx.Client(timeout=httpx.Timeout(240, connect=15))
        return self._http

    def spent_today(self) -> float:
        with self._db() as db:
            return db.execute("SELECT COALESCE(SUM(cost_usd),0) FROM calls WHERE day=?",
                              (self.cfg.today().isoformat(),)).fetchone()[0]

    def spend(self, days: int = 30) -> dict:
        """Totals for the operator. No text is stored, so none can be shown."""
        with self._db() as db:
            row = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0), COALESCE(SUM(completion_tokens),0), "
                "COALESCE(SUM(cached_tokens),0), COALESCE(SUM(cache_write_tokens),0), COALESCE(SUM(cost_usd),0), "
                "COUNT(DISTINCT job) FROM calls WHERE day >= date(?, ?)",
                (self.cfg.today().isoformat(), f"-{int(days)} days")).fetchone()
        cached_share = round(row[3] / row[1], 3) if row[1] else 0.0
        return {"days": days, "calls": row[0], "jobs": row[6], "prompt_tokens": row[1], "completion_tokens": row[2],
                "cached_tokens": row[3], "cache_write_tokens": row[4], "cached_share_of_input": cached_share,
                "cost_usd": round(row[5], 4), "spent_today_usd": round(self.spent_today(), 4),
                "daily_limit_usd": self.cfg.legal.daily_limit_usd}

    def _body(self, model: str, messages: list[dict], tools: list[Tool], search_sites: list[str] | None,
              max_tokens: int, extra: dict | None) -> dict:
        body: dict = {"model": model, "messages": messages, "max_tokens": max_tokens,
                      "provider": {"data_collection": "deny"}}
        specs: list[dict] = []
        if search_sites:
            specs.append({"type": "openrouter:web_search",
                          "parameters": {"engine": "exa", "allowed_domains": search_sites, "max_results": 5}})
        specs += [t.schema() for t in tools]
        if specs:
            body["tools"] = specs
        if self.cfg.legal.prompt_caching and model.startswith("anthropic/"):
            body["cache_control"] = {"type": "ephemeral"}
        body.update(extra or {})
        return body

    def _post(self, body: dict, key: str) -> dict:
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        problem = "no attempt was made"
        for attempt in range(len(RETRY_WAITS) + 1):
            if attempt:
                self._sleep(RETRY_WAITS[attempt - 1])
            try:
                r = self._client().post(URL, json=body, headers=headers)
            except Exception as e:                  # network, timeout
                problem = f"the model service could not be reached ({type(e).__name__})"
                continue
            if r.status_code == 200:
                try:
                    data = r.json()
                except ValueError:
                    data = None
                if isinstance(data, dict) and data.get("choices"):
                    return data
                problem = "the model service returned an answer in an unexpected shape"
                continue
            try:
                err = r.json().get("error")
                err = err.get("message") if isinstance(err, dict) else err
            except Exception:
                err = None
            problem = f"the model service refused the request (HTTP {r.status_code}: {str(err or 'no message')[:200]})"
            if r.status_code not in RETRY_STATUS:
                break
        raise LLMError(problem)

    def _log(self, job: str, role: str, model: str, usage: dict, reply: Reply) -> None:
        details = usage.get("prompt_tokens_details") or {}
        p, c = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
        cached, written = int(details.get("cached_tokens") or 0), int(details.get("cache_write_tokens") or 0)
        cost = usage.get("cost")
        if not isinstance(cost, (int, float)):
            cost = p * FALLBACK_PRICE["in"] + c * FALLBACK_PRICE["out"]
            log.warning("legal %s: the service reported no cost; counted %.4f from the token counts", role, cost)
        with self._db() as db:
            db.execute("INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?)", (
                self.cfg.now().strftime("%Y-%m-%d %H:%M:%S"), self.cfg.today().isoformat(), job, role, model,
                p, c, cached, written, float(cost)))
        reply.calls += 1
        reply.prompt_tokens += p
        reply.completion_tokens += c
        reply.cached_tokens += cached
        reply.cache_write_tokens += written
        reply.cost_usd += float(cost)

    def chat(self, role: str, model: str, messages: list[dict], *, tools: list[Tool] | None = None,
             search_sites: list[str] | None = None, max_tokens: int = 8000, max_rounds: int = 12,
             job: str = "", extra: dict | None = None, deadline: float | None = None) -> Reply:
        """One step of a job: call the model, run the tools it asks for, and return its final text.

        `messages` is extended in place with the model's turns and the tool results, so the caller
        can go on with the same conversation and the cached beginning stays byte for byte the same.
        `deadline` is a time.monotonic() value: once it has passed, no further call is made.
        """
        key = env("OPENROUTER_API_KEY")
        if not key:
            raise LLMError("the model key is not available to this tool")
        tools = tools or []
        by_name = {t.name: t for t in tools}
        reply = Reply(text="")
        for _ in range(max_rounds):
            if deadline is not None and time.monotonic() >= deadline:
                raise LLMError("the answer took too long and was stopped")
            limit = self.cfg.legal.daily_limit_usd
            if limit > 0 and self.spent_today() >= limit:
                raise LLMError(f"today's limit for legal work (${limit:g}) is used up; it resets tomorrow")
            data = self._post(self._body(model, messages, tools, search_sites, max_tokens, extra), key)
            self._log(job, role, model, data.get("usage") or {}, reply)
            msg = data["choices"][0].get("message") or {}
            for a in msg.get("annotations") or []:
                url = (a.get("url_citation") or {}).get("url") if a.get("type") == "url_citation" else None
                if url and url not in reply.cited:
                    reply.cited.append(url)
            calls = [c for c in msg.get("tool_calls") or [] if (c.get("function") or {}).get("name")]
            if not calls:
                reply.text = (msg.get("content") or "").strip()
                if not reply.text:
                    raise LLMError("the model returned an empty answer")
                messages.append({"role": "assistant", "content": reply.text})
                return reply
            # The model's turn goes back exactly as it came (its reasoning included), or the next call is refused.
            messages.append({k: v for k, v in msg.items() if k != "annotations"} | {"role": "assistant"})
            done = None
            for call in calls:
                fn = call["function"]
                result = self._run_tool(by_name.get(fn["name"]), fn)
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": str(result)})
                if isinstance(result, Final):
                    done = result
            if done is not None:            # the work was handed in through a tool: no further model call
                reply.text = str(done)
                return reply
        raise LLMError(f"the model did not finish within {max_rounds} rounds of tool calls")

    @staticmethod
    def _run_tool(tool: Tool | None, fn: dict) -> str:
        """A tool's failure is told to the model as text; it never ends the job by itself."""
        if tool is None:
            return f"error: there is no tool named {fn.get('name')!r}"
        try:
            args = json.loads(fn.get("arguments") or "{}")
            if not isinstance(args, dict):
                raise ValueError("arguments are not an object")
        except ValueError as e:
            return f"error: the arguments could not be read ({e})"
        try:
            out = tool.run(args)
            return out if isinstance(out, Final) else str(out)
        except Exception as e:                      # a bug in a tool of ours must not kill the job silently
            log.warning("legal tool %s failed: %s", tool.name, type(e).__name__)
            return f"error: the tool failed ({type(e).__name__}: {str(e)[:200]})"
