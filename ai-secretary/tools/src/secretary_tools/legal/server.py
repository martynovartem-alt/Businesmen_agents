"""MCP server `legal`: legal answers for the owner.

It runs in its own process and holds only the model key and the settings: it cannot read tasks
or reports. The assistant never answers law itself. It calls these tools and relays their text.

  legal_intake   takes the question; returns clarifying questions, a refusal, or a job number.
                 When the facts are enough, the job starts at once, in the background
  legal_run      waits for the job for up to five and a half minutes
  legal_result   picks up a job that was still running, or one whose wait was interrupted

A job runs in the background (jobs.py), so an interrupted or timed-out call loses nothing.
An answer that is not ready in time is delivered by a one-off scheduled check, which the
assistant creates with the text this server gives it. That check stays silent when the owner
already has the answer.

Questions are bounded. Each message of questions, whether from intake or from the writer in the
middle of the work, counts as a round. After two rounds nobody may ask again: the work goes on
and names what it had to assume.
"""
from __future__ import annotations

import asyncio
import logging

from mcp.server.fastmcp import FastMCP

from ..config import load_config
from .jobs import Jobs
from .llm import LLMError
from .pipeline import MAX_CONTEXT, Pipeline, questions_text

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s legal %(message)s")
mcp = FastMCP("legal")
WAIT_SECONDS = 330          # under Hermes' own limit of 420 seconds for one tool call
PICKUP_SECONDS = 20         # legal_result inside a chat turn: he is waiting for a reply to something else
CHECK_IN = "in 4m"          # Hermes' form for "once, four minutes from now"
MAX_ROUNDS = 2              # messages of questions per job
SILENT = 'Reply with exactly "[SILENT]" and nothing else: he already has this.'
NOTICE = "Готовлю ответ с проверкой по источникам, это займёт 3–6 минут. Напишу, когда будет готово."
STILL = "Ещё готовлю ответ. Пришлю, как только будет готово."
VERBATIM = ("Send `text` exactly as it is: the same lines and order, nothing added, nothing removed, no summary "
            "of your own. It is a checked legal text; your own wording would not be checked.")
NO_OWN_ANSWER = "Do not answer the legal question yourself."
_state: dict = {}


def state() -> tuple[Jobs, Pipeline]:
    if not _state:
        cfg = load_config()
        _state["cfg"], _state["jobs"], _state["pipeline"] = cfg, Jobs(cfg), Pipeline(cfg)
    return _state["jobs"], _state["pipeline"]


def _fail(reason: str) -> dict:
    return {"ok": False, "reason": reason,
            "instruction": "Tell him in one sentence in Russian that the legal answer could not be prepared right "
                           "now and why, in plain words. " + NO_OWN_ANSWER}


def _ask(job_id: str, text: str) -> dict:
    return {"ok": True, "ready": False, "brief": job_id, "text": text,
            "instruction": f"Send `text` exactly as it is and wait for his reply. Then call legal_intake with "
                           f"brief=\"{job_id}\" and his reply, in his own words, in `answers`. " + NO_OWN_ANSWER}


def _notice(summary: str) -> str:
    """What he reads before the wait: that the work has started, and how his question was understood."""
    summary = " ".join((summary or "").split())
    if not summary:
        return "Принял. " + NOTICE
    if len(summary) > 600:
        summary = summary[:600].rsplit(" ", 1)[0] + "…"
    return f"Принял. Понял задачу так: {summary}\n\n{NOTICE}"


def _start(jobs: Jobs, pipeline: Pipeline, job: dict) -> bool:
    """Start a ready job in the background. The writer may ask the owner only while rounds are left."""
    may_ask = int(job["rounds"]) < MAX_ROUNDS
    return jobs.start(job["id"], lambda j, b: pipeline.run(j, b, may_ask=may_ask))


def _context(jobs: Jobs, previous: str) -> str:
    """The earlier question and the answer he got, for a question that continues it."""
    prev = jobs.get(previous) if (previous or "").strip() else None
    if not prev or prev["status"] != "done":
        return ""
    asked = prev["request"] + ("\nЕго уточнения: " + prev["answers"].replace("\n", "; ") if prev["answers"] else "")
    return ("Он спрашивал: " + asked + "\n\nОн получил ответ:\n" + prev["text"])[:MAX_CONTEXT]


def intake(request: str = "", brief: str = "", answers: str = "", previous: str = "") -> dict:
    jobs, pipeline = state()
    if brief:
        job = jobs.get(brief)
        if job is None:
            return _fail(f"there is no legal job {brief!r}")
        if job["status"] != "asking":
            return _fail(f"job {job['id']} is past its questions (status {job['status']}): call legal_run or legal_result")
        job_id, request, rounds, context = job["id"], job["request"], job["rounds"] + 1, job["context"]
        answers = (job["answers"] + "\n" + (answers or "")).strip()
    else:
        if not (request or "").strip():
            return _fail("the request is empty")
        context = _context(jobs, previous)
        job_id, rounds = jobs.new(request.strip()), 0
        if context:
            jobs.save(job_id, context=context)
    try:
        r = pipeline.intake(request, answers, force=rounds >= MAX_ROUNDS, job=job_id, context=context)
    except LLMError as e:
        jobs.save(job_id, status="failed", error=str(e))
        return _fail(str(e))
    if r["refuse"]:
        jobs.save(job_id, status="refused", text=r["message"])
        return {"ok": True, "refused": True, "text": r["message"], "instruction": VERBATIM}
    if not r["ready"]:
        text = questions_text(r["questions"])
        jobs.save(job_id, status="asking", answers=answers, rounds=rounds, text=text)
        return _ask(job_id, text)
    jobs.save(job_id, status="ready", answers=answers, rounds=rounds, brief=r["brief"], text="")
    _start(jobs, pipeline, jobs.get(job_id))        # the work runs from here; «Принял» is never an empty promise
    return {"ok": True, "ready": True, "brief": job_id, "notice": _notice(r.get("summary") or ""),
            "instruction": f"Send `notice` exactly as it is, as a message of its own, before anything else. "
                           f"Then call legal_run(brief=\"{job_id}\") at once: it waits for the answer."}


def result(brief: str, wait: float = WAIT_SECONDS, scheduled: bool = False) -> dict:
    """The job's answer, waiting for it up to `wait` seconds. `scheduled`: the call comes from the one-off check."""
    jobs, pipeline = state()
    job = jobs.get(brief)
    if job is None:
        return _fail(f"there is no legal job {brief!r}")
    if job["status"] == "refused":
        return {"ok": True, "refused": True, "text": job["text"], "instruction": VERBATIM}
    if job["status"] == "ready":
        _start(jobs, pipeline, job)                 # a ready job that was somehow never started
    if job["status"] in ("ready", "running"):
        job = jobs.wait(job["id"], wait)
    if job["status"] == "asking":                   # at intake, or the writer stopped to ask a fact
        if not job["text"]:
            return _fail(f"job {job['id']} waits for his answers: call legal_intake with brief and answers")
        return _ask(job["id"], job["text"])
    if job["status"] in ("done", "failed"):
        if scheduled and job["delivered"]:          # he asked «готово?» before the check fired
            return {"ok": True, "done": True, "already_delivered": True, "instruction": SILENT}
        jobs.save(job["id"], delivered=1)
        if job["status"] == "failed":
            return _fail(job["error"] or "the job failed")
        return {"ok": True, "done": True, "brief": job["id"], "text": job["text"], "instruction": VERBATIM}
    if scheduled:                                   # a scheduled run cannot schedule another one: it waits again
        return {"ok": True, "done": False, "brief": job["id"],
                "instruction": "Call legal_result again with the same arguments, up to two more times. If it is "
                               "still not done after that, reply with exactly: «Ответ всё ещё готовится. Напиши "
                               "«готово?», и я проверю.» " + NO_OWN_ANSWER}
    prompt = (f'Вызови инструмент legal_result с brief="{job["id"]}" и scheduled=true и сделай, как сказано в поле '
              f'instruction его ответа. Готовый ответ — это поле text целиком, слово в слово, без вступления и '
              f'без пояснений.')
    return {"ok": True, "done": False, "brief": job["id"], "text": STILL, "check_in": CHECK_IN, "check_prompt": prompt,
            "instruction": "Send `text` exactly as it is. Then create a one-off job with the scheduling tool "
                           "(cronjob_manage): action=\"create\", schedule = the value of `check_in`, prompt = the "
                           "value of `check_prompt`, word for word, attach_to_session=true. It will bring him the "
                           "answer, and you will see it in this chat. " + NO_OWN_ANSWER}


@mcp.tool()
async def legal_intake(request: str = "", brief: str = "", answers: str = "", previous: str = "") -> dict:
    """Take a legal question from the owner. Call it first, for every legal question.

    First call: `request` is his question in his own words, whole. If the question continues an earlier
    legal answer, also pass that answer's job number in `previous`. If the result has `ready: false`, send
    its `text` (the clarifying questions) and, when he replies, call again with `brief` from the result and
    his reply in `answers`. If it has `ready: true`, follow `instruction`: send `notice`, then call legal_run.
    If it has `refused: true`, send `text` and stop. Never answer a legal question from your own knowledge.
    """
    return await asyncio.to_thread(intake, request, brief, answers, previous)


@mcp.tool()
async def legal_run(brief: str) -> dict:
    """Wait for the legal answer of a job that legal_intake marked ready. Takes several minutes.

    `done: true`: send `text` exactly as it is. `done: false`: it is still being prepared; follow `instruction`.
    `ready: false`: the work stopped on a question for him; send `text` and continue with legal_intake.
    `ok: false`: follow `instruction`. The job goes on in the background even if this call is cut short.
    """
    return await asyncio.to_thread(result, brief)


@mcp.tool()
async def legal_result(brief: str, scheduled: bool = False) -> dict:
    """Pick up a legal job that was still running, or whose wait was interrupted. Same answers as legal_run.

    In a chat it answers within seconds: the text if it is ready, or how to have it delivered later.
    `scheduled=true` is only for the one-off scheduled check, which may wait several minutes.
    """
    return await asyncio.to_thread(result, brief, WAIT_SECONDS if scheduled else PICKUP_SECONDS, scheduled)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
