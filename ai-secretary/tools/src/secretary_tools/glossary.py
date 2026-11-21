"""Glossary of names (S8): masters, partners, suppliers, brands, places.

Stored as YAML on the host (never in the repo). Shared by the speech-to-text
post-processor and the agent.

Format:
    terms:
      - canonical: YCLIENTS
        variants: [игреклаенс, вай клаентс, yclients, иклиентс]
        kind: system
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import yaml

# A variant replaces text in every later transcript, so it has to look like one name:
# long enough not to match ordinary short words, and never the bulk of a sentence.
MIN_VARIANT_LEN = 4
MAX_TERM_LEN = 60
MAX_VARIANT_WORDS = 4
MAX_VARIANTS = 40
MAX_TERMS = 500


def load(path: Path) -> list[dict]:
    """Terms with a usable canonical name. A damaged file or entry is skipped, never fatal."""
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return []
    out = []
    for t in (data.get("terms") or []) if isinstance(data, dict) else []:
        if isinstance(t, dict) and str(t.get("canonical") or "").strip():
            out.append({"canonical": str(t["canonical"]).strip(),
                        "variants": [str(v) for v in (t.get("variants") or []) if str(v).strip()],
                        "kind": str(t.get("kind") or "")})
    return out


def save(path: Path, terms: list[dict]) -> None:
    """Atomic write: a crash mid-save leaves the old file, not half of a new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".glossary-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            yaml.safe_dump({"terms": terms}, f, allow_unicode=True, sort_keys=False)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _clean_variants(variants: list[str] | None) -> set[str]:
    out = set()
    for v in variants or []:
        v = " ".join(str(v).split()).lower()
        if not v:
            continue
        if len(v) < MIN_VARIANT_LEN:
            raise ValueError(f"variant {v!r} is too short (min {MIN_VARIANT_LEN} letters): it would match ordinary words")
        if len(v) > MAX_TERM_LEN or len(v.split()) > MAX_VARIANT_WORDS:
            raise ValueError("a variant is one misspelt name, not a sentence")
        out.add(v)
    return out


def add(path: Path, canonical: str, variants: list[str] | None = None, kind: str = "") -> dict:
    canonical = " ".join(str(canonical).split())
    if not canonical:
        raise ValueError("empty term")
    if len(canonical) > MAX_TERM_LEN:
        raise ValueError("a glossary term is one name, not a sentence")
    new = _clean_variants(variants)
    terms = load(path)
    for t in terms:
        if t["canonical"].lower() == canonical.lower():
            merged = {v.lower() for v in t["variants"]} | new
            if len(merged) > MAX_VARIANTS:
                raise ValueError(f"too many variants for {canonical!r} (max {MAX_VARIANTS})")
            t["variants"] = sorted(merged)
            if kind:
                t["kind"] = kind
            save(path, terms)
            return t
    if len(terms) >= MAX_TERMS:
        raise ValueError("glossary is full")
    entry = {"canonical": canonical, "variants": sorted(new), "kind": kind}
    terms.append(entry)
    save(path, terms)
    return entry
