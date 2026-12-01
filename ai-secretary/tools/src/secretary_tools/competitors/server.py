"""MCP server `competitors`: one read-only tool. It holds the map keys and nothing else."""
from __future__ import annotations

import logging

from mcp.server.fastmcp import FastMCP

from ..config import load_config
from .finder import Finder

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s competitors %(message)s")
mcp = FastMCP("competitors")
_finder: Finder | None = None


@mcp.tool()
def find_competitors(where: str, radius_m: int | None = None) -> dict:
    """Places of the same kind around one of the owner's branches or any address.

    where = a branch name he uses ("Центральная") or a full address with the city.
    radius_m = metres, straight line; leave empty for the default (1000).
    If `ok` is true, send `text` exactly as it is. If `ok` is false there is no list: follow `instruction`.
    Prices are not available from the map services; do not estimate them.
    """
    global _finder
    if _finder is None:
        _finder = Finder(load_config())
    return _finder.find(where, radius_m)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
