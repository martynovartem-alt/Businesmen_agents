"""The owner's knowledge base: one text file per person, company or matter.

The folder is an Obsidian vault: plain Markdown, links in the [[Title]] form, a block id (^f3) on
every fact. Only this module writes there. The model supplies the words; the file name, the
folder, the layout and the dates are decided here.

A fact is never rewritten. A correction strikes the old line through and adds a new one, so the
card shows what was believed and when it changed.
"""
from __future__ import annotations

import difflib
import fcntl
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import yaml

from ..config import ClientConfig
from ..legal.mask import PATTERNS

KINDS = {"person": "Люди", "company": "Компании", "matter": "Дела"}
KIND_RU = {"person": "человек", "company": "компания", "matter": "дело"}
MAX_TITLE, MAX_FACT, MAX_SAID, MAX_DESCRIPTION = 80, 500, 600, 300
HIDDEN = {"ПОЧТА": "[почта скрыта]", "СЧЁТ": "[счёт скрыт]", "КАРТА": "[карта скрыта]", "СНИЛС": "[СНИЛС скрыт]",
          "ПАСПОРТ": "[паспорт скрыт]", "ТЕЛЕФОН": "[телефон скрыт]"}
FACT_LINE = re.compile(r"^- (?P<strike>~~)?(?P<day>\d{2}\.\d{2}\.\d{4}) · (?P<text>.*?)"
                       r"(?:~~ исправлено (?P<fixed>\d{2}\.\d{2}\.\d{4}))? \^f(?P<n>\d+)$")


class CardError(ValueError):
    """Bad input or a question for the owner. `ask` holds what to ask him, when there is something to ask."""

    def __init__(self, message: str, ask: str = "", **extra):
        super().__init__(message)
        self.ask, self.extra = ask, extra


NOT_IN_A_NAME = re.compile(r'[\\/:*?"<>|#^\[\]`]')      # characters a file name or an Obsidian link cannot hold


def key(text: str) -> str:
    """How two names are compared: case, ё, spaces and the characters a card name cannot hold do not matter."""
    text = NOT_IN_A_NAME.sub(" ", (text or "").replace("ё", "е").replace("Ё", "Е"))
    return re.sub(r"\s+", " ", text).strip(" .").casefold()


def redact(text: str) -> str:
    """Hide identifiers before anything is written: phone, e-mail, passport, SNILS, card and account numbers."""
    for kind, pattern in PATTERNS:
        if kind == "ПАСПОРТ":
            text = pattern.sub(lambda m: m.group(1) + HIDDEN[kind], text)
        else:
            text = pattern.sub(HIDDEN[kind], text)
    return text


def one_line(text: str, limit: int) -> str:
    """Model text made safe for one line of a card: no line breaks, no marks that the layout uses."""
    text = re.sub(r"\s+", " ", text or "").strip()
    for mark in ("~~", "[[", "]]", "^"):
        text = text.replace(mark, "")
    text = redact(text).strip(" ·")
    if len(text) > limit:
        raise CardError(f"too long ({len(text)} characters, the limit is {limit}): say it shorter")
    return text


def clean_title(text: str) -> str:
    title = NOT_IN_A_NAME.sub(" ", text or "")
    title = re.sub(r"\s+", " ", title).strip(" .")
    if not title:
        raise CardError("the card has no name")
    if len(title) > MAX_TITLE:
        raise CardError(f"the card name is too long (limit {MAX_TITLE} characters)")
    return title


def similar(a: str, b: str) -> bool:
    """Could these two names be one person or thing? «Лена» and «Лене», «Марат» and «Маратов»."""
    a, b = key(a), key(b)
    if a == b:
        return True
    prefix = len(os.path.commonprefix([a, b]))
    return prefix >= max(2, min(len(a), len(b)) - 1) or difflib.SequenceMatcher(None, a, b).ratio() >= 0.75


@dataclass
class Fact:
    n: int
    day: date
    text: str                    # may end with links: «… · [[Теннисный клуб]]»
    source: str = ""             # «со слов: «…»» or where an imported fact came from
    struck: bool = False
    fixed: date | None = None

    def public(self) -> dict:
        out = {"id": f"f{self.n}", "date": f"{self.day:%d.%m.%Y}", "text": self.text}
        if self.struck:
            out["no_longer_true"] = True
        return out


@dataclass
class Card:
    title: str
    kind: str
    description: str = ""
    aliases: list[str] = field(default_factory=list)
    created: date | None = None
    updated: date | None = None
    facts: list[Fact] = field(default_factory=list)

    def names(self) -> list[str]:
        return [self.title, *self.aliases]

    def brief(self) -> dict:
        return {"card": self.title, "kind": self.kind, "about": self.description, "other_names": self.aliases,
                "facts": sum(1 for f in self.facts if not f.struck),
                "updated": f"{self.updated:%d.%m.%Y}" if self.updated else ""}

    def render(self) -> str:
        head = {"type": self.kind, "aliases": self.aliases,
                "created": f"{self.created:%Y-%m-%d}", "updated": f"{self.updated:%Y-%m-%d}"}
        lines = ["---", yaml.safe_dump(head, allow_unicode=True, sort_keys=False).strip(), "---",
                 f"# {self.title}", "", self.description, "", "## Факты", ""]
        for f in self.facts:
            body = f"~~{f.day:%d.%m.%Y} · {f.text}~~ исправлено {f.fixed:%d.%m.%Y}" if f.struck \
                else f"{f.day:%d.%m.%Y} · {f.text}"
            lines.append(f"- {body} ^f{f.n}")
            if f.source:
                lines.append(f"    - {f.source}")
        return "\n".join(lines) + "\n"


def parse(text: str) -> Card:
    """Read a card this module wrote. Anything else is an error: nobody edits these files by hand."""
    parts = text.split("---\n", 2)
    if len(parts) != 3 or parts[0].strip():
        raise ValueError("no header block")
    head = yaml.safe_load(parts[1]) or {}
    if head.get("type") not in KINDS:
        raise ValueError(f"unknown card type {head.get('type')!r}")
    body = parts[2].split("\n")
    if not body or not body[0].startswith("# "):
        raise ValueError("no title line")
    card = Card(title=body[0][2:].strip(), kind=head["type"], aliases=[str(a) for a in head.get("aliases") or []],
                created=_day(head.get("created")), updated=_day(head.get("updated")))
    try:
        at = body.index("## Факты")
    except ValueError:
        raise ValueError("no facts section") from None
    card.description = " ".join(line.strip() for line in body[1:at] if line.strip())
    for line in body[at + 1:]:
        if not line.strip():
            continue
        m = FACT_LINE.match(line)
        if m:
            card.facts.append(Fact(n=int(m["n"]), day=datetime.strptime(m["day"], "%d.%m.%Y").date(), text=m["text"],
                                   struck=bool(m["strike"]),
                                   fixed=datetime.strptime(m["fixed"], "%d.%m.%Y").date() if m["fixed"] else None))
        elif line.startswith("    - ") and card.facts:
            card.facts[-1].source = line[6:].strip()
        else:
            raise ValueError(f"cannot read line {line[:60]!r}")
    return card


def _day(value) -> date | None:
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value), "%Y-%m-%d").date() if value else None


class Vault:
    def __init__(self, cfg: ClientConfig, root: Path | None = None):
        self.cfg = cfg
        self.root = Path(root or cfg.cards.vault_dir or cfg.data_dir / "vault")
        for folder in KINDS.values():
            (self.root / folder).mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ files
    @contextmanager
    def _lock(self):
        with open(self.root / ".lock", "w") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _path(self, card: Card) -> Path:
        path = (self.root / KINDS[card.kind] / f"{card.title}.md").resolve()
        if self.root.resolve() not in path.parents:        # a title can never point outside the vault
            raise CardError("bad card name")
        return path

    def _save(self, card: Card) -> None:
        card.updated = self.cfg.today()
        path = self._path(card)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(card.render(), encoding="utf-8")
        os.replace(tmp, path)

    def all(self) -> list[Card]:
        cards, self.unreadable = [], []
        for folder in KINDS.values():
            for path in sorted((self.root / folder).glob("*.md")):
                try:
                    cards.append(parse(path.read_text(encoding="utf-8")))
                except Exception as e:                      # a damaged file must not hide the other cards
                    self.unreadable.append((str(path.relative_to(self.root)), str(e)))
        return cards

    # ------------------------------------------------------------------ finding
    def lookup(self, name: str) -> list[Card]:
        """Cards this name can mean: the card with that title, else every card that has it as another name."""
        k, cards = key(name), self.all()
        exact = [c for c in cards if key(c.title) == k]
        return exact or [c for c in cards if k in map(key, c.aliases)]

    def one(self, name: str) -> Card:
        found = self.lookup(name)
        if not found:
            raise CardError(f"there is no card «{name}»", near=[c.brief() for c in self.near(name)])
        if len(found) > 1:
            titles = ", ".join(f"«{c.title}»" for c in found)
            raise CardError(f"«{name}» fits {len(found)} cards: {titles}", ask=f"Про кого речь: {titles}?")
        return found[0]

    def near(self, name: str) -> list[Card]:
        return [c for c in self.all() if any(similar(name, n) for n in c.names())]

    def index(self, limit: int = 200) -> list[dict]:
        cards = sorted(self.all(), key=lambda c: (c.updated or date.min, c.title), reverse=True)
        return [c.brief() for c in cards[:limit]]

    def find(self, query: str, limit: int = 8) -> list[dict]:
        """Cards that hold every word of the query, by word stems, with the fact lines that matched."""
        # word stems: «теннисном клубе» finds «Теннисный клуб». Short words are kept whole.
        words = [key(w)[:len(w) if len(w) <= 4 else min(5, len(w) - 1)] for w in re.findall(r"\w+", query or "") if len(w) > 2]
        if not words:
            return []
        out = []
        for c in self.all():
            names = key(" ".join(c.names()))
            head = names + " " + key(c.description)
            lines = [f for f in c.facts if not f.struck]
            hay = head + " " + key(" ".join(f.text for f in lines))
            if not all(w in hay for w in words):
                continue
            hits = [f.public() for f in lines if any(w in key(f.text) for w in words)]
            score = sum(2 if w in names else w in head for w in words)     # a hit in the name outranks one in the text
            out.append((score, c.updated or date.min, {**c.brief(), "matching_facts": hits[-5:]}))
        out.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [x[2] for x in out[:limit]]

    def read(self, name: str, last: int = 40) -> dict:
        c = self.one(name)
        live = [f for f in c.facts if not f.struck]
        return {**c.brief(), "facts_list": [f.public() for f in live[-last:]],
                "older_facts_not_shown": max(0, len(live) - last),
                "corrected_facts": sum(1 for f in c.facts if f.struck)}

    # ------------------------------------------------------------------ writing
    def add_fact(self, card: str, fact: str, source: str, *, kind: str = "", description: str = "",
                 aliases: list[str] | None = None, links: list[str] | None = None, new_card: bool = False,
                 day: date | None = None) -> dict:
        fact = one_line(fact, MAX_FACT)
        if not fact:
            raise CardError("the fact is empty")
        with self._lock():
            found = self.lookup(card)
            if len(found) > 1:
                titles = ", ".join(f"«{c.title}»" for c in found)
                raise CardError(f"«{card}» fits {len(found)} cards: {titles}", ask=f"Про кого речь: {titles}?")
            created = not found
            if created:
                c = self._new(card, kind, description, aliases or [], new_card)
            else:
                c = found[0]
            good, missing = [], []
            for name in links or []:
                other = self.lookup(name)
                if len(other) == 1 and other[0].title != c.title:
                    good.append(other[0].title)
                elif not other:
                    missing.append(name)
            text = fact + "".join(f" · [[{t}]]" for t in dict.fromkeys(good))
            if any(key(f.text) == key(text) and not f.struck for f in c.facts):
                return {"card": c.title, "kind": c.kind, "created": False, "already_there": True, "fact": text}
            n = max((f.n for f in c.facts), default=0) + 1
            c.facts.append(Fact(n=n, day=day or self.cfg.today(), text=text, source=one_line(source, MAX_SAID + 40)))
            self._save(c)
        return {"card": c.title, "kind": c.kind, "created": created, "about": c.description, "fact": text,
                "fact_id": f"f{n}", "links_without_a_card": missing}

    def create(self, title: str, kind: str, description: str, aliases: list[str] | None = None) -> bool:
        """A card with no facts yet, for cards the operator loads. False when the card is already there."""
        with self._lock():
            if self.lookup(title):
                return False
            self._save(self._new(title, kind, description, aliases or [], True))
        return True

    def _new(self, title: str, kind: str, description: str, aliases: list[str], confirmed: bool) -> Card:
        title = clean_title(title)
        if kind not in KINDS:
            raise CardError(f"there is no card «{title}» yet. To start one, pass kind (person, company or matter) "
                            "and a one-line description of who or what this is.",
                            near=[c.brief() for c in self.near(title)])
        description = one_line(description, MAX_DESCRIPTION)
        if not description:
            raise CardError(f"a new card needs one line about who or what «{title}» is",
                            ask=f"Кто это — «{title}»? Одной строкой, заведу карточку.")
        near = self.near(title)
        if near and not confirmed:
            titles = ", ".join(f"«{c.title}»" for c in near)
            raise CardError(f"«{title}» looks like an existing card: {titles}. If it is the same, use that card's "
                            "name. If his words make clear it is someone or something else, call again with "
                            "new_card=true. If you cannot tell, ask him.",
                            ask=f"«{title}» — это {titles} или кто-то другой?", near=[c.brief() for c in near])
        today = self.cfg.today()
        return Card(title=title, kind=kind, description=description, created=today, updated=today,
                    aliases=self._aliases(title, aliases, []))

    def _aliases(self, title: str, new: list[str], old: list[str]) -> list[str]:
        out = list(old)
        for a in new:
            a = clean_title(a)
            if key(a) != key(title) and key(a) not in map(key, out):
                out.append(a)
        return out

    def correct(self, card: str, fact_id: str, new_fact: str, source: str) -> dict:
        """Strike a fact through; with `new_fact`, add what is true now."""
        new_fact = one_line(new_fact, MAX_FACT)
        with self._lock():
            c = self.one(card)
            m = re.fullmatch(r"f?(\d+)", (fact_id or "").strip())
            old = next((f for f in c.facts if m and f.n == int(m.group(1))), None)
            if old is None or old.struck:
                raise CardError(f"card «{c.title}» has no fact {fact_id!r} to correct; read the card for the ids")
            old.struck, old.fixed = True, self.cfg.today()
            out = {"card": c.title, "struck": old.text, "fact": ""}
            if new_fact:
                n = max(f.n for f in c.facts) + 1
                c.facts.append(Fact(n=n, day=self.cfg.today(), text=new_fact, source=one_line(source, MAX_SAID + 40)))
                out.update(fact=new_fact, fact_id=f"f{n}")
            self._save(c)
        return out

    def describe(self, card: str, description: str = "", add_names: list[str] | None = None, new_title: str = "") -> dict:
        """Change the one-line description, add other names, or rename the card (links to it follow)."""
        with self._lock():
            c = self.one(card)
            if description:
                c.description = one_line(description, MAX_DESCRIPTION)
            c.aliases = self._aliases(c.title, add_names or [], c.aliases)
            old_title = c.title
            if new_title and key(clean_title(new_title)) != key(old_title):
                new_title = clean_title(new_title)
                if any(key(o.title) == key(new_title) for o in self.all()):
                    raise CardError(f"there already is a card «{new_title}»")
                old_path = self._path(c)
                c.title = new_title
                c.aliases = self._aliases(new_title, [old_title], [a for a in c.aliases if key(a) != key(new_title)])
                self._save(c)
                old_path.unlink()
                for other in self.all():                    # links elsewhere follow the new name
                    changed = False
                    for f in other.facts:
                        if f"[[{old_title}]]" in f.text:
                            f.text, changed = f.text.replace(f"[[{old_title}]]", f"[[{new_title}]]"), True
                    if changed:
                        self._save(other)
            else:
                self._save(c)
        return c.brief()
