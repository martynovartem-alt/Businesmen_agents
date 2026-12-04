"""MCP server `legal`. Step 0: three operator check tools and nothing else yet.

The legal tools themselves (intake, run, revise) are added in the next build steps. This server
runs in its own process and holds only the model key and the settings: it cannot read tasks or
reports. The three tools below answer questions that only a live run through Telegram can answer:

  legal_probe_wait      how long may one tool call run before Hermes or Telegram gives up
  legal_probe_file      does a Word file made here reach the chat
  legal_probe_incoming  can this process read a file the owner sent to the bot

They are for the operator. The assistant calls one only when asked for it by name.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP

from ..config import env, load_config
from .probe import describe_incoming, legal_dir, write_probe_docx

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s legal %(message)s")
log = logging.getLogger(__name__)
mcp = FastMCP("legal")
MAX_WAIT = 1500     # seconds; above the longest job the design expects (15 minutes)


def clamp_wait(seconds) -> int:
    try:
        n = int(seconds)
    except (TypeError, ValueError):
        n = 60
    return max(1, min(n, MAX_WAIT))


def readable_roots(cfg) -> list[Path]:
    """Where a file the owner sent may sit: Hermes' cache (new and old folder names), and the legal folder."""
    home = Path(env("HERMES_HOME", "/opt/data"))
    return [home / "cache", home / "document_cache", home / "image_cache", legal_dir(cfg)]


@mcp.tool()
async def legal_probe_wait(seconds: int = 60) -> dict:
    """Operator check, not for the owner's requests. Waits `seconds` (1 to 1500) and returns.

    Call it only when asked for this tool by name. Report `text` to the operator exactly as it is.
    """
    n = clamp_wait(seconds)
    log.info("probe wait: %s seconds", n)
    await asyncio.sleep(n)       # asleep, not blocked: the server still answers Hermes' pings
    return {"ok": True, "waited_seconds": n, "text": f"Инструмент ждал {n} секунд и вернул ответ."}


@mcp.tool()
def legal_probe_file(style: Literal["media", "path"] = "media") -> dict:
    """Operator check, not for the owner's requests. Makes a one-line Word file and says how to send it.

    Call it only when asked for this tool by name, then follow `instruction` exactly.
    """
    path = write_probe_docx(load_config())
    if style == "path":
        how = ("Reply with one short sentence in Russian and put the value of `path` in it as plain text, "
               "not in code formatting.")
    else:
        how = ("Reply with one short sentence in Russian. Then put the value of `attach` on a line of its own, "
               "exactly as it is, as the last line of your reply.")
    return {"ok": True, "path": str(path), "attach": f"MEDIA:{path}", "instruction": how}


@mcp.tool()
def legal_probe_incoming(path: str) -> dict:
    """Operator check, not for the owner's requests. Says whether this tool can read a file the owner sent.

    Pass the path from the note Hermes put into the message («It is saved at: ...»). The answer holds the
    kind of file and its size, never its content. Report the answer to the operator as it is.
    """
    return describe_incoming(path, readable_roots(load_config()))


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
