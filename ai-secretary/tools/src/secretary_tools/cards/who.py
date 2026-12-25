"""Whose words are these? Facts are written only from what the owner himself said.

The assistant talks to the owner and, during set-up and tests, to the operator. Both chats reach
the same tools, and a tool cannot see which chat called it. But Hermes stores every incoming
message, with the sender's ID, before it runs any tool. So a write must carry the words it is
based on (`said`), and this module looks for those words in the recent messages:

- found in a message from the owner            -> "owner": the fact is written
- found only in someone else's message         -> "other": a test chat or a scheduled run, nothing is written
- not found                                    -> "nobody": the model did not quote him, nothing is written
- the owner's ID or the message store missing  -> "unknown": nothing is written

This is also the link from every fact to its source: the quote is stored under the fact.
"""
from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

from ..config import ClientConfig, _hermes_home, env

MIN_QUOTE = 8          # letters and digits; shorter words could match anything


def squeeze(text: str) -> str:
    """Letters and digits only, so quotes, dashes, spaces and case cannot break a match."""
    return re.sub(r"[\W_]+", "", (text or "").replace("ё", "е").replace("Ё", "Е")).casefold()


def owner_id() -> str:
    return env("SECRETARY_OWNER_ID") or env("TELEGRAM_HOME_CHANNEL")


def recent_messages(db_path: Path, since: float) -> list[tuple[str, str]]:
    """(sender ID, text) of the messages people sent since `since`, newest first."""
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    try:
        rows = db.execute(
            "SELECT s.user_id, m.content FROM messages m JOIN sessions s ON s.id = m.session_id "
            "WHERE m.role = 'user' AND m.timestamp >= ? ORDER BY m.id DESC LIMIT 400", (since,)).fetchall()
    finally:
        db.close()
    return [(str(uid or ""), str(content or "")) for uid, content in rows]


def said_by(cfg: ClientConfig, said: str, *, db_path: Path | None = None, now: float | None = None) -> str:
    quote = squeeze(said)
    owner = owner_id()
    db_path = db_path or _hermes_home() / "state.db"
    if not owner or not db_path.exists():
        return "unknown"
    if len(quote) < MIN_QUOTE:
        return "nobody"
    since = (now if now is not None else time.time()) - cfg.cards.quote_window_minutes * 60
    try:
        messages = recent_messages(db_path, since)
    except sqlite3.Error:
        return "unknown"
    hit = "nobody"
    for sender, text in messages:
        if quote in squeeze(text):
            if sender == owner:
                return "owner"
            hit = "other"
    return hit


def last_owner_message_age(db_path: Path | None = None, now: float | None = None) -> float | None:
    """Seconds since the owner's last message, or None when none is stored. For the operator's check."""
    owner, db_path = owner_id(), db_path or _hermes_home() / "state.db"
    if not owner or not db_path.exists():
        return None
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    try:
        row = db.execute("SELECT MAX(m.timestamp) FROM messages m JOIN sessions s ON s.id = m.session_id "
                         "WHERE m.role = 'user' AND s.user_id = ?", (owner,)).fetchone()
    finally:
        db.close()
    return None if not row or row[0] is None else (now if now is not None else time.time()) - float(row[0])
