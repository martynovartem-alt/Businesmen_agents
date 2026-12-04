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


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
