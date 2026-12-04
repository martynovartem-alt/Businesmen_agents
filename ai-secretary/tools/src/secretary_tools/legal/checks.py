"""Code checks of a legal answer, and the final text the owner gets.

A model's word that a norm says something is not enough. Every source in an answer carries a
quote, and this code looks the quote up in the stored text of the page the model opened. A
source fails when its page was never opened, the quote is not there, or the act lost force.
A failed source never reaches the owner as a source: its mark in the text is replaced and the
problem is listed under «Не удалось проверить».
"""
from __future__ import annotations

import re

from .sources import Page

MIN_QUOTE = 20
MARK = re.compile(r"\[(\d{1,2})\]")
UNCONFIRMED = "[источник не подтверждён]"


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
        problems.append({"n": n, "problem": f"в тексте есть ссылка [{n}], а источника с таким номером нет"})
    if not marks:
        problems.append({"n": 0, "problem": "в тексте ответа нет ни одной ссылки вида [1]"})
    for s in sources:
        n, url, quote = s.get("n"), (s.get("url") or "").strip(), s.get("quote") or ""
        page = pages.get(url)
        if n not in marks:
            problems.append({"n": n, "problem": f"источник [{n}] не использован в тексте ответа"})
        elif page is None:
            problems.append({"n": n, "problem": f"страница источника [{n}] не открывалась через open_page"})
        elif page.status == "not_in_force":
            problems.append({"n": n, "problem": f"акт в источнике [{n}] утратил силу"})
        elif len(norm(quote)) < MIN_QUOTE:
            problems.append({"n": n, "problem": f"в источнике [{n}] нет дословной цитаты (нужно от {MIN_QUOTE} знаков)"})
        elif norm(quote) not in norm(page.text):
            problems.append({"n": n, "problem": f"цитата источника [{n}] не найдена на его странице дословно"})
    return problems


def problems_for_model(problems: list[dict]) -> str:
    return ("ПРОВЕРКА ИСТОЧНИКОВ НЕ ПРОЙДЕНА:\n" + "\n".join(f"- {p['problem']}" for p in problems)
            + "\nИсправь: открой нужную страницу, возьми цитату дословно или убери утверждение. "
              "Потом вызови submit_answer снова.")


def render(sub: dict, pages: dict[str, Page], failed: list[dict], disputed: list[str],
           lawyer_threshold_rub: int) -> str:
    """The message for Telegram, built by code from what the writer submitted: plain lines, no markdown."""
    bad = {p["n"] for p in failed if p.get("n")}
    answer = MARK.sub(lambda m: UNCONFIRMED if int(m.group(1)) in bad else m.group(0), (sub.get("answer") or "").strip())
    out = [answer]

    def block(title: str, items: list[str]) -> None:
        items = [str(i).strip() for i in items if str(i).strip()]
        if items:
            out.append(title + "\n" + "\n".join(f"- {i}" for i in items))

    block("Исходил из того, что:", sub.get("assumptions") or [])
    lines = []
    for s in sub.get("sources") or []:
        if s.get("n") in bad:
            continue
        page = pages.get((s.get("url") or "").strip())
        edition = ""
        if page and page.edition:
            edition = f", ред. от {page.edition}" + (f" (с изм. от {page.amended})" if page.amended else "")
        lines.append(f"[{s.get('n')}] {s.get('norm') or 'источник'}{edition}\n{s.get('url')}")
    if lines:
        out.append("Источники:\n" + "\n".join(lines))
    block("Не удалось проверить:", [p["problem"] for p in failed] + list(sub.get("unverified") or []))
    block("Спорные места (проверяющий не согласился):", disputed)
    block("Проверь сам:", sub.get("check_yourself") or [])
    stakes = sub.get("stakes_rub")
    if isinstance(stakes, (int, float)) and lawyer_threshold_rub and stakes >= lawyer_threshold_rub:
        amount = f"{lawyer_threshold_rub:,}".replace(",", " ")
        out.append(f"Цена вопроса от {amount} ₽: перед тем как действовать, покажи это юристу.")
    return "\n\n".join(out)
