"""Identifiers are swapped for tokens before a legal model call and swapped back afterwards.

Covers text only: a phone number, an e-mail, a SNILS, a passport number, a bank account or a
card number typed in a message. A photographed page reaches a model as a picture and cannot be
masked (docs/LEGAL.md). Names of people and companies are not masked: the owner agreed that the
other party's name may reach the model, and a contract or a claim cannot be written without it.
"""
from __future__ import annotations

import re

# Order matters: the longer and more specific patterns run first.
PATTERNS = [
    ("ПОЧТА", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("СЧЁТ", re.compile(r"(?<!\d)\d{20}(?!\d)")),
    ("КАРТА", re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)")),
    ("СНИЛС", re.compile(r"(?<!\d)\d{3}-\d{3}-\d{3}[ -]\d{2}(?!\d)")),
    ("ПАСПОРТ", re.compile(r"(?i)(?<=паспорт)(\D{0,40}?)(\d{2}\s?\d{2}\s?(?:№\s?)?\d{6})(?!\d)")),
    ("ТЕЛЕФОН", re.compile(r"(?<![\d\w])(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)")),
]


class Masker:
    """One per job: the same value always gets the same token, and only this object can swap it back."""

    def __init__(self):
        self._by_value: dict[str, str] = {}
        self._by_token: dict[str, str] = {}

    def _token(self, kind: str, value: str) -> str:
        if value not in self._by_value:
            n = sum(1 for t in self._by_token if t.startswith(f"[{kind}-")) + 1
            token = f"[{kind}-{n}]"
            self._by_value[value], self._by_token[token] = token, value
        return self._by_value[value]

    def mask(self, text: str) -> str:
        for kind, pattern in PATTERNS:
            if kind == "ПАСПОРТ":       # keep the words between «паспорт» and the number, hide the number
                text = pattern.sub(lambda m: m.group(1) + self._token(kind, m.group(2)), text)
            else:
                text = pattern.sub(lambda m: self._token(kind, m.group(0)), text)
        return text

    def unmask(self, text: str) -> str:
        for token, value in self._by_token.items():
            text = text.replace(token, value)
        return text

    @property
    def count(self) -> int:
        return len(self._by_token)
