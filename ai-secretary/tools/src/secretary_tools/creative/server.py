"""MCP server `creative`: one tool that asks a stronger writing model for the text of a creative session.

It runs in its own process and holds nothing but the model key and the settings. It cannot read
tasks or reports, and the writing model it calls has no tools at all.
"""
from __future__ import annotations

import logging
from typing import Literal

from mcp.server.fastmcp import FastMCP

from ..config import load_config
from .writer import Writer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s creative %(message)s")
mcp = FastMCP("creative")
_writer: Writer | None = None


def writer() -> Writer:
    global _writer
    if _writer is None:
        _writer = Writer(load_config())
    return _writer


@mcp.tool()
def creative_draft(step: Literal["options", "develop", "critique"], brief: str,
                   chosen: str = "", material: str = "", answers: str = "") -> dict:
    """Write one step of a creative session with the stronger writing model.

    step="options": six different ideas for the brief.
    step="develop": the full worked-out text for the idea he picked; pass that idea (and his remarks) in `chosen`.
    step="critique": what could go wrong and what is undecided; pass the developed text in `material`.

    `brief` is the owner's request in his own words, every time. `answers` is what he replied to your
    questions (for whom, what is fixed, the tone), in his own words. step="options" is refused without
    it, so ask him first.
    If `ok` is true, send `text` exactly as it is. If `ok` is false there is no text: follow `instruction`
    and do not write the ideas yourself in its place.
    """
    return writer().draft(step, brief, chosen, material, answers)


@mcp.tool()
def write_text(kind: Literal["message", "rewrite"], material: str, wishes: str = "", to: str = "") -> dict:
    """Write a text the owner will send or post himself, in his own voice, with the stronger writing model.

    kind="message": a message to a person or to his team. `material` is what he wants to say, in his own
    words, whole; `to` is who it is for («Аня, администратор», «партнёр, покерный клуб», «команда»).
    kind="rewrite": a post, an announcement or a description to shorten, enliven or reword. `material` is
    the source text, whole; `wishes` is what he asked for («короче», «более продающий», «без слова …»).
    The tool adds what it has learnt about his tone by itself. If `ok` is true, follow `instruction`.
    If `ok` is false there is no text: say so in one sentence and do not write the text yourself.
    """
    return writer().write(kind, material, wishes, to)


@mcp.tool()
def style_remember(rule: str = "", example: str = "") -> dict:
    """Remember how the owner wants his texts written, so the next one needs fewer tries.

    `rule`: his remark about a draft, as one general sentence in Russian («Без описаний атмосферы: сразу
    к делу», «Не писать про падения и неудачи»). `example`: a finished text he accepted, whole.
    Save a rule when he corrects a draft, an example when he accepts one. Never save facts about people.
    """
    return writer().remember(rule, example)


@mcp.tool()
def style_show() -> dict:
    """What has been learnt about his tone: the rules and the accepted texts. Use it when he asks."""
    return {"ok": True, **writer().style()}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
