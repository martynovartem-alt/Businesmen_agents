"""Code checks of a legal answer, and the final text the owner gets.

A model's word that a norm says something is not enough. Every source in an answer carries a
quote, and this code looks the quote up in the stored text of the page the model opened. A
source fails when its page was never opened, the quote is not there, or the act lost force.
A sentence that rests on a failed source is cut from the answer, and what was cut is named
under «Не удалось проверить».

One kind of source needs no quote: an act cited only to say that it lost force (`repealed`).
There the proof is the mark on the page itself, which the reader stored as the page's status.

Numbers are checked too. A number in the answer must be in the task, on an opened page or in a
result of the calculator; a number the model worked out by itself is named to the owner.
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from .sources import Page

MIN_QUOTE = 20
MARK = re.compile(r"\[(\d{1,2})\]")
# What the owner reads about a failed source. The model gets the longer `problem` text.
OWNER = {"unopened": "страницу с этой нормой открыть не удалось",
         "quote": "цитата не совпала с текстом на странице",
         "noquote": "нет дословной цитаты со страницы",
         "repealed": "акт утратил силу",
         "notrepealed": "на странице нет отметки, что акт утратил силу"}


def norm(text: str) -> str:
    """Make a quote and a page comparable: same quotes, dashes, spaces, ё and case."""
    text = (text or "").replace("ё", "е").replace("Ё", "Е")
    text = re.sub(r"[«»“”„\"']", '"', text)
    text = re.sub(r"[–—−‑]", "-", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def check_citations(answer: str, sources: list[dict], pages: dict[str, Page]) -> list[dict]:
    """Problems found, one per source or mark. An empty list means every source stands."""
    problems: list[dict] = []
    numbers = [s.get("n") for s in sources]
    marks = {int(n) for n in MARK.findall(answer or "")}
    for n in sorted(marks - set(numbers)):
        problems.append({"n": n, "kind": "nosource", "problem": f"в тексте есть ссылка [{n}], а источника с таким номером нет"})
    if not marks:
        problems.append({"n": 0, "kind": "nomarks", "problem": "в тексте ответа нет ни одной ссылки вида [1]"})
    for s in sources:
        n, url, quote = s.get("n"), (s.get("url") or "").strip(), s.get("quote") or ""
        page = pages.get(url)
        if n not in marks:
            problems.append({"n": n, "kind": "unused", "problem": f"источник [{n}] не использован в тексте ответа"})
        elif page is None:
            problems.append({"n": n, "kind": "unopened", "problem": f"страница источника [{n}] не открывалась через open_page"})
        elif s.get("repealed"):         # cited only to say the act lost force: the page's own mark is the proof
            if page.status != "not_in_force":
                problems.append({"n": n, "kind": "notrepealed", "problem": f"источник [{n}] назван утратившим силу, "
                                                                           f"а на его странице такой отметки нет"})
        elif page.status == "not_in_force":
            problems.append({"n": n, "kind": "repealed", "problem": f"акт в источнике [{n}] утратил силу"})
        elif len(norm(quote)) < MIN_QUOTE:
            problems.append({"n": n, "kind": "noquote", "problem": f"в источнике [{n}] нет дословной цитаты (нужно от {MIN_QUOTE} знаков)"})
        elif norm(quote) not in norm(page.text):
            problems.append({"n": n, "kind": "quote", "problem": f"цитата источника [{n}] не найдена на его странице дословно"})
    return problems


def problems_for_model(problems: list[dict]) -> str:
    return ("ПРОВЕРКА ИСТОЧНИКОВ НЕ ПРОЙДЕНА:\n" + "\n".join(f"- {p['problem']}" for p in problems)
            + "\nИсправь: открой нужную страницу, возьми цитату дословно или убери утверждение. "
              "Акт, утративший силу, оставь источником только с repealed=true и только чтобы сказать, "
              "что он не действует. Потом вызови submit_answer снова.")


# ---- numbers -------------------------------------------------------------------------------------
_DATE = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")
# «ст. 617», «п. 5.27», «№ 1479», «статьи 392.3»: the number of a norm or a document, not a quantity
_REF = re.compile(r"(?i)(?:стать\w*|ст\.|пункт\w*|подп\.|п\.|част\w*|ч\.|абз\.|№|\bN|раздел\w*|глав\w*|приложени\w*)"
                  r"\s*\d+(?:\.\d+)*")
_NUMBER = re.compile(r"(?<![\w.,])\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?(?!\w)|(?<![\w.,])\d+(?:[.,]\d+)?(?!\w)")


def _numbers(text: str, strip_refs: bool) -> list[tuple[str, Decimal]]:
    text = MARK.sub(" ", text or "")
    text = _DATE.sub(lambda m: f" {int(m.group(1))} ; {int(m.group(2))} ; {m.group(3)} ", text)
    if strip_refs:
        text = _REF.sub(" ", text)
    out = []
    for m in _NUMBER.finditer(text):
        try:
            out.append((m.group(0).strip(), Decimal(re.sub(r"[   ]", "", m.group(0)).replace(",", "."))))
        except InvalidOperation:
            continue
    return out


def check_numbers(answer: str, allowed_texts: list[str]) -> list[str]:
    """Numbers in the answer that are not in the task, on an opened page or in a calculator result.

    Only numbers that can be the result of counting are checked: one with a fraction, or a whole
    number from a thousand up that is not a year. «30 дней» and «ст. 617» are left alone.
    """
    allowed = {v for t in allowed_texts for _, v in _numbers(t, False)}
    seen, out = set(), []
    for raw, v in _numbers(answer, True):
        whole = v == v.to_integral_value()
        counted = not whole or (v >= 1000 and not 1900 <= v <= 2100)
        if counted and v not in allowed and v not in seen:
            seen.add(v)
            out.append(raw)
    return out


def numbers_for_model(odd: list[str]) -> str:
    return ("ПРОВЕРКА ЧИСЕЛ НЕ ПРОЙДЕНА: этих чисел нет ни в задаче, ни на открытых страницах, ни в результатах calc: "
            + "; ".join(odd) + ". Посчитай их инструментом calc и перенеси результат как есть, или убери. "
            "Потом вызови submit_answer снова.")


# ---- the text ------------------------------------------------------------------------------------
def _sentences(line: str) -> list[str]:
    """Split a line into sentences without breaking «п. 1 ст. 617» or «ГК РФ. Новый…» in the wrong place.

    A full stop ends a sentence only when a capital letter follows and the word before it is not a short
    abbreviation. Where this is unsure the sentences stay together, so a cut takes too much rather than
    leaving half a sentence behind.
    """
    out, start = [], 0
    for m in re.finditer(r"[.!?…]+(?=\s+[А-ЯЁA-Z«\"—–(])", line):
        last = re.search(r"([\w\]\)»\"%₽]+)$", line[start:m.start()])
        token = last.group(1) if last else ""
        if token.endswith(("]", ")", "»", '"', "%", "₽")) or len(token) >= 3 or token.isdigit():
            out.append(line[start:m.end()])
            start = m.end()
    out.append(line[start:])
    return [s.strip() for s in out if s.strip()]


def cut_failed(answer: str, bad: set[int]) -> str:
    """The answer without the sentences that rest on a failed source.

    A mark covers the sentences of its line since the previous mark: writers put one mark after two
    sentences that say one thing. So when a mark fails, that whole group goes, not only its last
    sentence. Sentences after the last mark of a line carry no claim to a source and stay. A heading
    whose every line was cut goes too.
    """
    if not bad:
        return (answer or "").strip()
    blocks = []
    for block in re.split(r"\n\s*\n", answer or ""):
        lines, first_kept = [], False
        rows = [ln for ln in block.split("\n") if ln.strip()]
        for i, line in enumerate(rows):
            mark = re.match(r"\s*(?:[—–\-•]|\d+[.)])\s+", line)   # the bullet or the number the line starts with
            lead, body = (mark.group(0), line[mark.end():]) if mark else ("", line)
            kept, group = [], []
            for s in _sentences(body):
                group.append(s)
                found = MARK.findall(s)
                if found:
                    if not any(int(n) in bad for n in found):
                        kept += group
                    group = []
            kept += group
            if kept:
                lines.append(lead + " ".join(kept))
                first_kept = first_kept or i == 0
        heading_only = (len(lines) == 1 and len(rows) > 1 and first_kept
                        and not re.search(r"[.!?…»\")\]]$", lines[0].strip()))
        if lines and not heading_only:
            blocks.append("\n".join(lines))
    return "\n\n".join(blocks).strip()


def _read_on(page: Page) -> str:
    try:
        return datetime.fromisoformat(page.fetched_at).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return ""


def source_line(s: dict, page: Page | None) -> str:
    """One source as the owner sees it: the norm, the edition of the page, when it was read, the link."""
    name = f"[{s.get('n')}] {s.get('norm') or 'источник'}"
    if s.get("repealed"):
        return f"{name} — утратил силу (отметка на странице)\n{s.get('url')}"
    parts = [name]
    if page is not None:
        if page.edition:
            parts.append(f"ред. от {page.edition}" + (f" (с изм. от {page.amended})" if page.amended else ""))
        else:
            parts.append("редакция на странице не указана")
        if page.site == "sudact.ru":
            parts.append("по агрегатору sudact.ru")
        if _read_on(page):
            parts.append(f"открыто {_read_on(page)}")
    return ", ".join(parts) + f"\n{s.get('url')}"


def render(sub: dict, pages: dict[str, Page], failed: list[dict], disputed: list[str],
           lawyer: list[str], notes: list[str] | None = None) -> str:
    """The message for Telegram, built by code from what the writer submitted: plain lines, no markdown.

    The short conclusion comes first, then what the writer assumed, then the reasons. `disputed` are the
    points where the examiner and the writer did not agree; `lawyer` are the reasons to pay a lawyer;
    `notes` are further things that could not be checked, such as numbers the model counted by itself.
    """
    bad = {p["n"] for p in failed if p.get("n")}
    by_n = {s.get("n"): s for s in sub.get("sources") or []}
    answer = cut_failed(sub.get("answer") or "", bad)
    head, _, rest = answer.partition("\n\n")
    out = [head.strip()]

    def block(title: str, items: list[str]) -> None:
        items = [str(i).strip() for i in items if str(i).strip()]
        if items:
            out.append(title + "\n" + "\n".join(f"- {i}" for i in items))

    block("Исходил из того, что:", sub.get("assumptions") or [])
    if rest.strip():
        out.append(rest.strip())
    lines = [source_line(s, pages.get((s.get("url") or "").strip()))
             for s in sub.get("sources") or [] if s.get("n") not in bad]
    if lines:
        out.append("Источники:\n" + "\n".join(lines))
    cut = []
    for p in failed:
        if p.get("kind") in OWNER and p.get("n") in by_n:
            cut.append(f"{by_n[p['n']].get('norm') or 'источник'}: {OWNER[p['kind']]}; фразы, которые на неё опирались, "
                       f"убраны из ответа")
        elif p.get("kind") == "nosource":
            cut.append("В ответе была ссылка без источника; фраза с ней убрана")
    block("Не удалось проверить:", cut + list(notes or []) + list(sub.get("unverified") or []))
    if disputed:
        out.append("Спорные места:\n" + "\n".join(f"{i}. {d}" for i, d in enumerate(disputed, 1)))
    block("Проверь сам:", sub.get("check_yourself") or [])
    if lawyer:
        out.append("Здесь стоит заплатить юристу: " + "; ".join(lawyer) + ".")
    return "\n\n".join(o for o in out if o)
