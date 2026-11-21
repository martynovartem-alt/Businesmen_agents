"""Correct known names in a transcript using the glossary (S8).

Two passes: exact variants and names (case-insensitive, whole words), then a
fuzzy pass for longer words close to a known *misspelling*. The fuzzy pass does
not match against the correct names themselves: an inflected name ("Алексею",
"Марии") is correct Russian and must stay as spoken. The agent sees the
corrected text and still confirms every capture, so a wrong fix is visible.

Usage: secretary-glossary-fix <transcript.txt> [--glossary path]   (rewrites in place)
"""
from __future__ import annotations

import argparse
import difflib
import re
from pathlib import Path

from .. import glossary
from ..config import load_config

WORD = re.compile(r"[\wЁё-]+", re.UNICODE)


def fix(text: str, terms: list[dict], fuzzy_cutoff: float = 0.84) -> str:
    # pass 1: exact variants, longest first so multi-word variants win
    pairs, misspellings = [], []
    for t in terms:
        canon = t["canonical"]
        pairs.append((canon, canon))
        for v in t.get("variants", []):
            pairs.append((v, canon))
            if v.lower() != canon.lower():
                misspellings.append((v, canon))
    pairs.sort(key=lambda p: -len(p[0]))
    for variant, canon in pairs:
        # function replacement: the name is inserted literally, never read as a regex template
        text = re.sub(rf"(?<![\wЁё]){re.escape(variant)}(?![\wЁё])", lambda _m, c=canon: c, text,
                      flags=re.IGNORECASE)

    # pass 2: fuzzy single words (5+ letters) against single-word misspellings only
    lookup = {}
    for variant, canon in misspellings:
        if " " not in variant and len(variant) >= 5:
            lookup[variant.lower()] = canon
    canon_set = {t["canonical"] for t in terms}

    def repl(mt: re.Match) -> str:
        w = mt.group(0)
        if len(w) < 5 or w in canon_set:
            return w
        hit = difflib.get_close_matches(w.lower(), lookup.keys(), n=1, cutoff=fuzzy_cutoff)
        return lookup[hit[0]] if hit else w

    return WORD.sub(repl, text)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--glossary")
    a = ap.parse_args()
    gpath = Path(a.glossary) if a.glossary else load_config().glossary_path
    p = Path(a.path)
    p.write_text(fix(p.read_text(encoding="utf-8"), glossary.load(gpath)), encoding="utf-8")


if __name__ == "__main__":
    main()
