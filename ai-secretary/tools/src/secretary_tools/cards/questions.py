"""Questions waiting for the owner.

When something about a person, a company or a matter cannot be settled from his words, it is
not guessed: it is put here as a question, and the assistant asks it in the chat, a few at a
time, when he says he has a minute. The operator loads questions (`secretary-ops cards-ask`);
later the nightly pass will add its own.

A question may carry facts that were left out until he confirms («это про теннисный клуб?»).
When he says yes, this module writes them into the cards itself, with the day he first said them
and his confirming words as the source. The model does not retype them.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from ..config import ClientConfig
from ..sheets import parse_date
from .store import CardError, Vault, one_line, redact

SCHEMA = """
CREATE TABLE IF NOT EXISTS questions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, text TEXT NOT NULL, card TEXT,
  on_yes TEXT, status TEXT NOT NULL DEFAULT 'open', asked_at TEXT, verdict TEXT, answer TEXT, answered_at TEXT
);
CREATE TABLE IF NOT EXISTS marks (name TEXT PRIMARY KEY, value TEXT);
"""
BATCH = 3
VERDICTS = ("yes", "no", "answered", "later", "drop")
MAX_QUESTION = 400


class Questions:
    def __init__(self, cfg: ClientConfig, vault: Vault):
        self.cfg, self.vault = cfg, vault
        self._db = sqlite3.connect(cfg.data_dir / "cards.db", timeout=15, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)

    def _now(self) -> str:
        return self.cfg.now().strftime("%Y-%m-%d %H:%M")

    # ------------------------------------------------------------------ the operator's side
    def add(self, text: str, card: str = "", on_yes: list[dict] | None = None) -> int | None:
        """Queue a question. None when the same question is already waiting or was answered."""
        text = " ".join((text or "").split())
        if not text or len(text) > MAX_QUESTION:
            raise CardError(f"a question is one or two sentences, up to {MAX_QUESTION} characters")
        if self._db.execute("SELECT 1 FROM questions WHERE text=? AND status!='dropped'", (text,)).fetchone():
            return None
        for f in on_yes or []:
            if not f.get("card") or not f.get("text"):
                raise CardError("each prepared fact needs `card` and `text`")
        cur = self._db.execute("INSERT INTO questions(created, text, card, on_yes) VALUES (?,?,?,?)",
                               (self._now(), text, (card or "").strip(),
                                json.dumps(on_yes, ensure_ascii=False) if on_yes else None))
        return cur.lastrowid

    def all(self) -> list[dict]:
        return [dict(r) for r in self._db.execute("SELECT * FROM questions ORDER BY id")]

    def open_count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM questions WHERE status='open'").fetchone()[0]

    # ------------------------------------------------------------------ the chat's side
    def next(self, mark_asked: bool) -> list[dict]:
        """The next few open questions, oldest first."""
        rows = self._db.execute("SELECT id, text, card FROM questions WHERE status='open' ORDER BY "
                                "asked_at IS NOT NULL, id LIMIT ?", (BATCH,)).fetchall()
        if mark_asked:
            for r in rows:
                self._db.execute("UPDATE questions SET asked_at=? WHERE id=?", (self._now(), r["id"]))
        return [{"question_id": r["id"], "question": r["text"], "about_card": r["card"] or ""} for r in rows]

    def offer_due(self) -> bool:
        """True once a day while questions wait: the assistant may then offer them in one line."""
        if not self.open_count():
            return False
        today = self.cfg.today().isoformat()
        row = self._db.execute("SELECT value FROM marks WHERE name='offered'").fetchone()
        if row and row["value"] == today:
            return False
        self._db.execute("INSERT INTO marks(name, value) VALUES ('offered', ?) "
                         "ON CONFLICT(name) DO UPDATE SET value=excluded.value", (today,))
        return True

    def answer(self, question_id: int, verdict: str, said: str) -> dict:
        """Record his answer. On «yes», write the facts the question was holding back."""
        if verdict not in VERDICTS:
            raise CardError(f"verdict must be one of {', '.join(VERDICTS)}")
        q = self._db.execute("SELECT * FROM questions WHERE id=?", (int(question_id),)).fetchone()
        if q is None:
            raise CardError(f"there is no question {question_id}")
        if q["status"] != "open":
            raise CardError(f"question {question_id} is already closed")
        words = redact(" ".join((said or "").split()))[:600]
        written = []
        if verdict == "yes" and q["on_yes"]:
            source = f"источник: сообщение владельца, подтвердил {self.cfg.today():%d.%m.%Y}: «{words}»"
            for f in json.loads(q["on_yes"]):
                day = parse_date(f.get("date")) or self.cfg.today()
                r = self.vault.add_fact(f["card"], f["text"], one_line(source, 700), kind=f.get("kind", ""),
                                        description=f.get("about", ""), aliases=f.get("other_names"),
                                        links=f.get("links"), new_card=True, day=day)
                if not r.get("already_there"):
                    written.append({"card": r["card"], "fact": r["fact"].split(" · [[")[0]})
        status = {"later": "open", "drop": "dropped"}.get(verdict, "answered")
        if verdict == "later":      # stays open and goes to the end of the line
            self._db.execute("UPDATE questions SET asked_at=? WHERE id=?", (self._now(), q["id"]))
        else:
            self._db.execute("UPDATE questions SET status=?, verdict=?, answer=?, answered_at=? WHERE id=?",
                             (status, verdict, words, self._now(), q["id"]))
        return {"question_id": q["id"], "question": q["text"], "about_card": q["card"] or "", "verdict": verdict,
                "written": written, "left": self.open_count()}

    def drop_all(self) -> int:
        return self._db.execute("UPDATE questions SET status='dropped', verdict='drop', answered_at=? "
                                "WHERE status='open'", (self._now(),)).rowcount
