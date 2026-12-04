"""Legal sources: the allow-list and the page reader.

The model never browses. It asks for a page by address; this module checks the address against
the allow-list, opens the page from the VM, takes the legal text out of the site's own layout,
and keeps the exact text for seven days. The citation check later compares every quote with
this stored text, so what is kept here is what the owner's answer is checked against.

Per-site rules were written from pages saved from the VM on 4 December 2026 (ConsultantPlus,
Garant, sudact.ru). Any other allowed site falls back to the whole visible text of the page.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin

from ..config import ClientConfig
from .probe import SITES, UA, _host, decode, on_list, visible_text

KEEP_DAYS = 7
MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5
MIN_TEXT = 200              # less than this is a block page or an empty shell, not a legal text
PART_CHARS = 30_000         # what one open_page call hands to the model


class SourceError(Exception):
    """The page cannot be used as a source. The message is told to the model as it is."""


@dataclass
class Page:
    url: str
    site: str
    title: str
    text: str
    edition: str | None         # "ред. от", DD.MM.YYYY
    amended: str | None         # "с изм. от", DD.MM.YYYY
    status: str                 # in_force | not_in_force | unknown
    notice: str                 # the site's own words about the status, if any
    fetched_at: str


@dataclass(frozen=True)
class Rule:
    text: tuple[str, ...]               # class or id of the blocks that hold the legal text; "name*" is a prefix
    title: tuple[str, ...] = ()         # blocks that name the act and its edition
    notice: tuple[str, ...] = ()        # blocks where the site says whether the act is in force
    drop: tuple[str, ...] = ()          # blocks inside the text that are the site's own inserts
    toc: tuple[str, ...] = ()           # the block with the act's table of contents: links to its articles
    cut: tuple[str, ...] = ()           # the text ends where the first of these lines begins
    silent_means_in_force: bool = False  # the site flags acts that lost force and says nothing otherwise


RULES = {
    "consultant.ru": Rule(text=("document-page__content",), title=("document-page__title-link", "document-page__title"),
                          notice=("document-page__balloon",), drop=("document__insert", "doc-roll"),
                          toc=("document-page__toc",), silent_means_in_force=True),
    "garant.ru": Rule(text=("doc_content",), cut=("Открыть документ в", "<< ")),
    "sudact.ru": Rule(text=("law_text_body", "lawchunkbody_*"), title=("search3ppTitle",), notice=("contentInfo",)),
}

# The norm resolver: the acts behind most of an owner's questions, and where each lives on ConsultantPlus.
# A code in several parts is one entry; the article is looked for in each part's table of contents.
# The document numbers were opened and checked on 4 December 2026.
ACTS = {
    "ГК": ("Гражданский кодекс РФ", (5142, 9027, 34154, 64629)),
    "НК": ("Налоговый кодекс РФ", (19671, 28165)),
    "ТК": ("Трудовой кодекс РФ", (34683,)),
    "ЖК": ("Жилищный кодекс РФ", (51057,)),
    "ГПК": ("Гражданский процессуальный кодекс РФ", (39570,)),
    "АПК": ("Арбитражный процессуальный кодекс РФ", (37800,)),
    "КоАП": ("Кодекс РФ об административных правонарушениях", (34661,)),
    "ЗоЗПП": ("Закон РФ «О защите прав потребителей»", (305,)),
    "ООО": ("Федеральный закон «Об обществах с ограниченной ответственностью»", (17819,)),
    "ПДн": ("Федеральный закон «О персональных данных»", (61801,)),
    "Реклама": ("Федеральный закон «О рекламе»", (58968,)),
    "Лицензирование": ("Федеральный закон «О лицензировании отдельных видов деятельности»", (113658,)),
}
ACT_ROOT = "https://www.consultant.ru/document/cons_doc_LAW_{}/"

_VOID = {"br", "img", "hr", "meta", "link", "input", "source", "area", "base", "col", "embed", "param", "track", "wbr"}
_SKIP = {"script", "style", "noscript", "svg", "iframe", "button", "form", "nav", "header", "footer", "select"}
_BREAK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "table", "blockquote"}
_EDITION = re.compile(r"ред\.\s*от\s*(\d{2}\.\d{2}\.\d{4})")
_AMENDED = re.compile(r"с\s+изм\.\s*от\s*(\d{2}\.\d{2}\.\d{4})")
_LOST = re.compile(r"утратил\w*\s+силу|не\s+действу|отмен[её]н|недействующ", re.I)
_VALID = re.compile(r"действующ", re.I)


def _matches(tokens: tuple[str, ...], classes: list[str], ident: str) -> bool:
    for t in tokens:
        if t.endswith("*"):
            if any(c.startswith(t[:-1]) for c in classes) or ident.startswith(t[:-1]):
                return True
        elif t in classes or t == ident:
            return True
    return False


class _Grab(HTMLParser):
    """The text of every block whose class or id is in `want`, without the blocks in `drop`.

    Real pages leave tags unclosed, so nesting is counted only for the tag that opened a block:
    a wanted <div> ends at its own </div>, however many <p> inside it were never closed.
    """

    def __init__(self, want: tuple[str, ...], drop: tuple[str, ...] = ()):
        super().__init__(convert_charrefs=True)
        self.want, self.drop = want, drop
        self.root, self.depth = "", 0           # the tag of the wanted block we are in, and how deep in that tag
        self.skip_tag, self.skip = "", 0        # the same for a block whose text is not wanted
        self.out: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes, ident = (a.get("class") or "").split(), a.get("id") or ""
        if not self.depth:
            if tag not in _VOID and _matches(self.want, classes, ident):
                self.root, self.depth = tag, 1
                self.out.append("\n")
            return
        if tag == self.root:
            self.depth += 1
        if self.skip:
            if tag == self.skip_tag:
                self.skip += 1
        elif tag not in _VOID and (tag in _SKIP or _matches(self.drop, classes, ident)):
            self.skip_tag, self.skip = tag, 1
        elif tag in _BREAK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if self.skip:
            if tag == self.skip_tag:
                self.skip -= 1
        elif tag in _BREAK:
            self.out.append("\n")
        if tag == self.root:
            self.depth -= 1

    def handle_data(self, data):
        if self.depth and not self.skip:
            self.out.append(data)


class _Links(HTMLParser):
    """The links inside the blocks in `want`, as (address, words). Nesting is counted as in _Grab."""

    def __init__(self, want: tuple[str, ...]):
        super().__init__(convert_charrefs=True)
        self.want = want
        self.root, self.depth = "", 0
        self.href, self.words = "", []
        self.out: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if not self.depth:
            if tag not in _VOID and _matches(self.want, (a.get("class") or "").split(), a.get("id") or ""):
                self.root, self.depth = tag, 1
            return
        if tag == self.root:
            self.depth += 1
        if tag == "a" and a.get("href"):
            self.href, self.words = a["href"], []

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag == "a" and self.href:
            words = _tidy("".join(self.words)).replace("\n", " ")
            if words:
                self.out.append((self.href, words))
            self.href = ""
        if tag == self.root:
            self.depth -= 1

    def handle_data(self, data):
        if self.depth and self.href:
            self.words.append(data)


def contents(url: str, html: str, want: tuple[str, ...]) -> list[str]:
    """The act's table of contents, one line per entry: the heading and the address of its page on the same site."""
    if not want:
        return []
    links = _Links(want)
    links.feed(html)
    lines = []
    for href, words in links.out:
        full = urljoin(url, href)
        if _host(full) == _host(url):
            lines.append(f"{words} — {full}")
    return lines


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t\xa0  ]+", " ", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()


def grab(html: str, want: tuple[str, ...], drop: tuple[str, ...] = ()) -> str:
    if not want:
        return ""
    g = _Grab(want, drop)
    g.feed(html)
    return _tidy("".join(g.out))


def extract(url: str, html: str, fetched_at: str) -> Page:
    """Take the legal text, the act's name, its edition and its status out of one page."""
    host = _host(url)
    site = next((s for s in RULES if host == s or host.endswith("." + s)), host)
    rule = RULES.get(site)
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    page_title = _tidy(re.sub(r"<[^>]+>", " ", m.group(1))) if m else ""
    page_title = re.sub(r"\s*[\\|]\s*(КонсультантПлюс|ГАРАНТ)\s*$", "", page_title)
    if rule is None:
        return Page(url, site, page_title, visible_text(html), None, None, "unknown", "", fetched_at)
    text = grab(html, rule.text, rule.drop)
    for marker in rule.cut:             # the site's own links and navigation after the legal text
        at = text.find(marker)
        if at > 0:
            text = text[:at].strip()
    toc = contents(url, html, rule.toc)
    if toc:                             # a whole act's page: the model finds an article here, or sees there is none
        text = (text + "\n\n" if text else "") + "ОГЛАВЛЕНИЕ:\n" + "\n".join(toc)
    head = grab(html, rule.title)
    notice = grab(html, rule.notice)
    where = head + "\n" + page_title
    edition, amended = _EDITION.search(where), _AMENDED.search(where)
    if _LOST.search(notice):
        status = "not_in_force"
    elif _VALID.search(notice) or (rule.silent_means_in_force and not notice and text):
        status = "in_force"
    else:
        status = "unknown"
    return Page(url, site, page_title or head.replace("\n", " "), text, edition.group(1) if edition else None,
                amended.group(1) if amended else None, status, notice.replace("\n", " ")[:200], fetched_at)


class Sources:
    def __init__(self, cfg: ClientConfig, http=None):
        self.cfg = cfg
        self._http = http
        self.sites = [*SITES, *cfg.legal.extra_sites]
        self._db_path = cfg.data_dir / "legal.db"
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS pages(url TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, page TEXT NOT NULL)")

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_path, timeout=15, isolation_level=None)

    def _client(self):
        if self._http is None:
            import httpx
            self._http = httpx.Client(timeout=httpx.Timeout(25, connect=8), follow_redirects=False)
        return self._http

    def allowed(self, url: str) -> bool:
        return bool(re.match(r"https?://", url or "")) and on_list(url, self.sites)

    def _fetch(self, url: str) -> tuple[str, str]:
        """Follow redirects by hand: every hop must stay on the allow-list."""
        for _ in range(MAX_REDIRECTS + 1):
            if not self.allowed(url):
                raise SourceError(f"this address is not on the list of legal sources: {_host(url) or url[:60]}")
            try:
                r = self._client().get(url, headers={"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"})
            except Exception as e:
                raise SourceError(f"the site did not answer ({type(e).__name__})") from e
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = str(r.url.join(r.headers["location"]))
                continue
            if r.status_code != 200:
                raise SourceError(f"the site refused the page (HTTP {r.status_code})")
            if len(r.content) > MAX_BYTES:
                raise SourceError("the page is too large to read")
            return url, decode(r.content, getattr(r, "charset_encoding", None))
        raise SourceError("the page redirects too many times")

    def open(self, url: str) -> Page:
        """The page as a source: from the seven-day store, or opened now and stored."""
        url = (url or "").strip()
        if not self.allowed(url):
            raise SourceError(f"this address is not on the list of legal sources: {_host(url) or url[:60]}")
        now = self.cfg.now()
        with self._db() as db:
            row = db.execute("SELECT fetched_at, page FROM pages WHERE url=?", (url,)).fetchone()
        if row and datetime.fromisoformat(row[0]) > now - timedelta(days=KEEP_DAYS):
            return Page(**json.loads(row[1]))
        final, html = self._fetch(url)
        page = extract(final, html, now.isoformat(timespec="seconds"))
        page.url = url          # the address the model asked for is the one its citation will carry
        if len(page.text) < MIN_TEXT and page.status != "not_in_force":   # "lost force" is a fact worth returning
            raise SourceError("the page has no readable legal text (a block page, or a page that needs a browser)")
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO pages VALUES (?,?,?)",
                       (url, page.fetched_at, json.dumps(asdict(page), ensure_ascii=False)))
        return page

    def find_article(self, act: str, article: str) -> tuple[str, list[Page]]:
        """Where an article of a known act lives, or the plain fact that the act has no such article.

        Returns the text for the model and the contents pages it was read from, so that a citation of
        the contents itself («за статьёй 619 идёт 620») can pass the quote check.
        """
        key = next((k for k in ACTS if k.casefold() == (act or "").strip().casefold()), None)
        number = (article or "").strip().rstrip(".")
        if key is None:
            return f"ОШИБКА: акта «{act}» в списке нет. Есть: {', '.join(ACTS)}. Для остального используй поиск.", []
        if not re.fullmatch(r"\d+(?:\.\d+)*(?:-\d+)?", number):
            return f"ОШИБКА: «{article}» не похоже на номер статьи. Пример: 617 или 392.3.", []
        name, parts = ACTS[key]
        opened: list[Page] = []
        base = re.match(r"\d+", number).group(0)
        near: list[str] = []
        for doc in parts:
            try:
                page = self.open(ACT_ROOT.format(doc))
            except SourceError as e:
                return f"ОШИБКА: оглавление акта «{name}» открыть не удалось ({e}). Попробуй поиск.", opened
            opened.append(page)
            lines = [ln for ln in page.text.split("\n") if " — https://" in ln]
            hit = [ln for ln in lines if re.match(rf"Статья {re.escape(number)}\.?\s", ln)]
            if hit:
                return f"{name}: {hit[0]}\nОглавление: {page.url}", opened
            near += [ln for ln in lines if re.match(rf"Статья {base}(?:\.\d+)*\.?\s", ln)]
        text = f"В оглавлении акта «{name}» статьи {number} нет."
        if near:
            text += " Есть: " + "; ".join(near[:4])
        return text + "\nОглавление: " + "; ".join(p.url for p in opened), opened

    def stored(self, url: str) -> Page | None:
        with self._db() as db:
            row = db.execute("SELECT page FROM pages WHERE url=?", ((url or "").strip(),)).fetchone()
        return Page(**json.loads(row[0])) if row else None


def for_model(page: Page, part: int = 1, find: str = "") -> str:
    """What the model gets from open_page: a header with the facts, then the text or the part asked for."""
    status = {"in_force": "действует", "not_in_force": "УТРАТИЛ СИЛУ", "unknown": "статус на странице не указан"}[page.status]
    head = (f"ИСТОЧНИК: {page.url}\nНАЗВАНИЕ: {page.title}\n"
            f"РЕДАКЦИЯ: {page.edition or 'на странице не указана'}"
            + (f" (с изм. от {page.amended})" if page.amended else "") + f"\nСТАТУС: {status}\n")
    if find.strip():
        paras = page.text.split("\n")
        needle = find.strip().casefold()
        hits = [i for i, p in enumerate(paras) if needle in p.casefold()]
        if not hits:
            return head + f"\nСлова «{find.strip()}» на странице не найдены."
        keep = sorted({j for i in hits[:12] for j in (i - 1, i, i + 1) if 0 <= j < len(paras)})
        return head + f"\nФРАГМЕНТЫ СО СЛОВАМИ «{find.strip()}»:\n" + "\n".join(paras[j] for j in keep)
    parts = max(1, -(-len(page.text) // PART_CHARS))
    part = min(max(1, int(part or 1)), parts)
    body = page.text[(part - 1) * PART_CHARS: part * PART_CHARS]
    note = f"\n[часть {part} из {parts}; другую часть даст part=N, поиск по странице даст find]" if parts > 1 else ""
    return head + "\nТЕКСТ:\n" + body + note
