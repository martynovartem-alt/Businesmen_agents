#!/usr/bin/env python3
"""Add the `cards` tool server to a config.yaml that is already in use.

config.yaml is copied into the data folder on the first start only, so a server added later has
to be put into the live file. Run on the VM, from the ai-secretary folder:

    python3 scripts/live_config_cards.py data/hermes/config.yaml

Safe to run twice. A copy of the file is kept next to it before anything is changed.
"""
import re
import shutil
import sys
import time
from pathlib import Path

BLOCK = '''  # Knowledge cards (docs/CARDS.md): people, companies and matters as text files in an Obsidian vault.
  cards:
    command: /usr/local/bin/secretary-cards-mcp
    env:
      SECRETARY_CONFIG: "${SECRETARY_CONFIG}"
      HERMES_HOME: "${HERMES_HOME}"
      TELEGRAM_HOME_CHANNEL: "${TELEGRAM_HOME_CHANNEL}"
      SECRETARY_OWNER_ID: "${SECRETARY_OWNER_ID}"
    timeout: 30
'''


def patch(text: str) -> tuple[str, list[str]]:
    done = []
    if "secretary-cards-mcp" not in text:
        m = re.search(r"^mcp_servers:[ \t]*(#.*)?\n", text, flags=re.M)
        if not m:
            raise SystemExit("no 'mcp_servers:' line found; add the block from scripts/live_config_cards.py by hand")
        text = text[:m.end()] + BLOCK + text[m.end():]
        done.append("added the cards server")
    m = re.search(r"^([ \t]+telegram:[ \t]*\[)([^\]\n]*)(\])", text, flags=re.M)
    if not m:
        raise SystemExit("no 'telegram: [...]' line under platform_toolsets; add mcp-cards to it by hand")
    if "mcp-cards" not in m.group(2):
        text = text[:m.start()] + m.group(1) + m.group(2).rstrip() + ", mcp-cards" + m.group(3) + text[m.end():]
        done.append("gave the Telegram chat the cards tools")
    return text, done


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    path = Path(sys.argv[1])
    old = path.read_text(encoding="utf-8")
    new, done = patch(old)
    if not done:
        print("nothing to change: the cards server is already in this file")
        return
    backup = path.with_name(path.name + time.strftime(".before-cards-%Y%m%d-%H%M"))
    shutil.copy2(path, backup)
    path.write_text(new, encoding="utf-8")
    print("; ".join(done) + f". Copy of the old file: {backup}")


if __name__ == "__main__":
    main()
