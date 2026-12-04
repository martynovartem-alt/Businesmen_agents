"""Step 0 of legal support: checks that are run on the VM before the skill itself is built.

  sources   which legal sites give their text to a program from this machine
  search    does the writer model accept web search limited to those sites together with a tool of ours
  page      does the writer model read a photographed page or a scanned PDF

The three checks that need Telegram (file delivery, incoming files, a long tool call) are the
probe tools in server.py. How to run all of them: docs/LEGAL.md.

Nothing here is used by the assistant in normal work. Nothing read from a page or a file is
written to a log; `page` prints what the model read to the operator's terminal only.
"""
from __future__ import annotations

import base64
import re
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..config import ClientConfig, env

CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0 Safari/537.36")
MAX_FILE_BYTES = 15 * 1024 * 1024

# The allow-list of the design: official sites, the two reference systems, one aggregator.
SITES = ["pravo.gov.ru", "vsrf.ru", "ksrf.ru", "kad.arbitr.ru", "sudrf.ru", "nalog.gov.ru",
         "consultant.ru", "garant.ru", "sudact.ru"]


@dataclass(frozen=True)
class Target:
    tier: str          # A official · B reference system · C aggregator · - not on the list, for comparison
    site: str
    url: str
    expect: str = ""   # words that must be in the page; "" = only check that the site answers


TARGETS = [
    Target("A", "pravo.gov.ru", "http://pravo.gov.ru/"),
    Target("A", "publication.pravo.gov.ru", "http://publication.pravo.gov.ru/"),
    Target("A", "vsrf.ru", "https://www.vsrf.ru/documents/all/8481", "Гражданского кодекса"),
    Target("A", "ksrf.ru", "https://www.ksrf.ru/"),
    Target("A", "kad.arbitr.ru", "https://kad.arbitr.ru/"),
    Target("A", "sudrf.ru", "https://sudrf.ru/"),
    Target("A", "nalog.gov.ru", "https://www.nalog.gov.ru/"),
    Target("B", "consultant.ru", "https://www.consultant.ru/document/cons_doc_LAW_32670/", "статьи 651"),
    Target("B", "consultant.ru", "https://www.consultant.ru/document/cons_doc_LAW_9027/", "Гражданский кодекс"),
    Target("B", "garant.ru", "https://base.garant.ru/10164072/", "Гражданский кодекс"),
    Target("C", "sudact.ru", "https://sudact.ru/law/postanovlenie-plenuma-verkhovnogo-suda-rf-ot-23062015/",
           "Пленум"),
    Target("-", "zakonrf.info", "https://www.zakonrf.info/gk/617/", "Статья 617"),
    Target("-", "rulaws.ru", "https://rulaws.ru/gk-rf-chast-2/Razdel-IV/Glava-34/paragraph-1/Statya-615/",
           "Статья 615"),
    Target("-", "legalacts.ru", "https://legalacts.ru/kodeks/GK-RF-chast-2/razdel-iv/glava-34/ss-1/statja-617/",
           "Статья 617"),
]

_BLOCKED = re.compile(
    r"captcha|ddos-guard|checking your browser|доступ\s+(?:к\s+сайту\s+)?(?:ограничен|запрещ[её]н)|"
    r"похож\w*\s+на\s+автоматическ|enable javascript|включите javascript|устаревш\w+\s+верси\w+\s+браузера", re.I)
_EDITION = re.compile(r"(?:\bред\.|редакци[яию])\s*от\s*(\d{1,2}\.\d{2}\.\d{4})", re.I)
_META_CHARSET = re.compile(rb"charset=[\"']?([\w-]+)", re.I)


class ProbeError(Exception):
    """A check could not be made at all (no key, no file). The message is for the operator."""


def _client(http=None):
    if http is not None:
        return http
    import httpx
    # a site that drops the connection must not hold the check for long: 8 seconds to connect, 25 to read
    return httpx.Client(timeout=httpx.Timeout(25, connect=8), follow_redirects=True)


def decode(body: bytes, header_charset: str | None = None, expect: str = "") -> str:
    """Page bytes to text. Russian legal sites still serve windows-1251, often without saying so in the header."""
    tried: list[str] = []
    meta = _META_CHARSET.search(body[:4000])
    for name in (header_charset, meta.group(1).decode("ascii", "ignore") if meta else None, "utf-8", "cp1251"):
        name = (name or "").lower()
        if not name or name in tried:
            continue
        tried.append(name)
        try:
            text = body.decode(name)
        except (UnicodeDecodeError, LookupError):
            continue
        if not expect or expect in text:
            return text
    return body.decode("utf-8", "replace")


def visible_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", html)).strip()


def check_source(target: Target, http=None) -> dict:
    """Open one page the way the skill's reader will, and say what came back."""
    row = {"tier": target.tier, "site": target.site, "url": target.url, "status": None, "chars": 0,
           "edition": None, "seconds": 0.0}
    started = time.monotonic()
    try:
        r = _client(http).get(target.url, headers={"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"})
    except Exception as e:                      # DNS, refused connection, TLS, timeout
        why = type(e).__name__
        if "CERTIFICATE_VERIFY_FAILED" in str(e):   # some state sites use a Russian root certificate
            why = "its certificate is not trusted by this machine"
        row["verdict"] = f"no answer ({why})"
        row["seconds"] = round(time.monotonic() - started, 1)
        return row
    row["seconds"] = round(time.monotonic() - started, 1)
    row["status"] = r.status_code
    text = visible_text(decode(r.content, getattr(r, "charset_encoding", None), target.expect))
    row["chars"] = len(text)
    found = bool(target.expect) and target.expect in text
    m = _EDITION.search(text)
    row["edition"] = m.group(1) if m else None
    if r.status_code != 200:
        row["verdict"] = f"refused (HTTP {r.status_code})"
    elif found:
        row["verdict"] = "text readable"
    elif _BLOCKED.search(text[:4000]):
        row["verdict"] = "answers with a block page"
    elif target.expect:
        row["verdict"] = "answers, expected words not found"
    else:
        row["verdict"] = "answers (text not checked)"
    return row


def check_sources(http=None, extra: list[Target] | None = None) -> list[dict]:
    """All pages at once, answers in the order of the list. A site that never answers then costs
    its own timeout and not the sum of everyone's."""
    from concurrent.futures import ThreadPoolExecutor
    http = _client(http)
    targets = [*TARGETS, *(extra or [])]
    with ThreadPoolExecutor(max_workers=len(targets)) as pool:
        return list(pool.map(lambda t: check_source(t, http), targets))


def format_sources(rows: list[dict], summary: bool = True) -> str:
    lines = [f"{'tier':4} {'site':26} {'HTTP':>4} {'chars':>7} {'sec':>5}  {'edition':10}  verdict"]
    for r in rows:
        lines.append(f"{r['tier']:4} {r['site']:26} {str(r['status'] or '-'):>4} {r['chars']:>7} "
                     f"{r['seconds']:>5}  {r['edition'] or '-':10}  {r['verdict']}")
    if not summary:             # a page the operator named: there is no list to sum up
        return "\n".join(lines)
    readable = {t: sorted({r["site"] for r in rows if r["tier"] == t and r["verdict"] == "text readable"})
                for t in ("A", "B", "C")}
    lines += ["",
              f"official sites with readable text:   {', '.join(readable['A']) or 'none'}",
              f"reference systems with readable text: {', '.join(readable['B']) or 'none'}",
              f"aggregators with readable text:       {', '.join(readable['C']) or 'none'}"]
    if not readable["B"]:
        lines.append("STOP: neither reference system can be read from here. The design depends on them.")
    return "\n".join(lines)


def _key() -> str:
    key = env("OPENROUTER_API_KEY")
    if not key:
        raise ProbeError("OPENROUTER_API_KEY is not set in this environment")
    return key


def _post(body: dict, http=None) -> tuple[int, dict]:
    r = _client(http).post(CHAT_URL, json=body, timeout=300,
                           headers={"Authorization": f"Bearer {_key()}", "Content-Type": "application/json"})
    try:
        data = r.json()
    except ValueError:
        data = {}
    return r.status_code, data if isinstance(data, dict) else {}


def _error_text(data: dict) -> str:
    err = data.get("error")
    if isinstance(err, dict):
        err = err.get("message")
    return str(err or "no error message in the answer")[:300]


def search_request(model: str, sites: list[str], engine: str = "auto") -> dict:
    """One request that carries web search limited to the allow-list AND a tool of our own."""
    return {
        "model": model, "max_tokens": 1500, "provider": {"data_collection": "deny"},
        "messages": [
            {"role": "system", "content": "Ты помощник юриста. Сначала найди нужную страницу поиском. Затем "
                                          "вызови open_page с адресом найденной страницы. Текст не пересказывай."},
            {"role": "user", "content": "Найди текст статьи 617 Гражданского кодекса РФ и открой эту страницу."}],
        "tools": [
            {"type": "openrouter:web_search",
             "parameters": {"engine": engine, "allowed_domains": sites, "max_results": 5}},
            {"type": "function", "function": {
                "name": "open_page", "description": "Open one page of an allowed legal site and return its text.",
                "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}}],
    }


def _host(url: str) -> str:
    m = re.match(r"https?://([^/:?#]+)", url or "")
    return m.group(1).lower() if m else ""


def on_list(url: str, sites: list[str]) -> bool:
    host = _host(url)
    return any(host == s or host.endswith("." + s) for s in sites)


def read_search_answer(status: int, data: dict, sites: list[str]) -> dict:
    """Turn the service's answer into the three facts the check is about."""
    if status != 200:
        return {"accepted": False, "status": status, "error": _error_text(data)}
    msg = ((data.get("choices") or [{}])[0].get("message") or {})
    cited = [a.get("url_citation", {}).get("url", "") for a in msg.get("annotations") or []
             if a.get("type") == "url_citation"]
    cited = [u for u in dict.fromkeys(cited) if u]
    opened = ""
    for call in msg.get("tool_calls") or []:
        fn = call.get("function") or {}
        if fn.get("name") == "open_page":
            m = re.search(r'"url"\s*:\s*"([^"]+)"', fn.get("arguments") or "")
            opened = m.group(1) if m else ""
    usage = data.get("usage") or {}
    tool_use = usage.get("server_tool_use") or usage.get("server_tool_use_details") or {}
    return {"accepted": True, "status": 200,
            "searches": tool_use.get("web_search_requests"),
            "cited": cited[:5], "cited_off_list": [u for u in cited if not on_list(u, sites)][:5],
            "open_page_called": bool(opened), "open_page_url": opened,
            "open_page_on_list": bool(opened) and on_list(opened, sites),
            "cost_usd": usage.get("cost")}


def check_search(cfg: ClientConfig, engine: str = "auto", http=None) -> dict:
    sites = [*SITES, *cfg.legal.extra_sites]
    status, data = _post(search_request(cfg.legal.writer_model, sites, engine), http)
    return {"model": cfg.legal.writer_model, "engine": engine, **read_search_answer(status, data, sites)}


def format_search(r: dict) -> str:
    head = f"model {r['model']} · search engine {r['engine']}"
    if not r["accepted"]:
        return f"{head}\nREFUSED: HTTP {r['status']}: {r['error']}"
    lines = [head, "request with search and our own tool together: accepted",
             f"searches made: {r['searches'] if r['searches'] is not None else 'not reported'}",
             f"pages cited: {len(r['cited'])}" + "".join(f"\n   {u}" for u in r["cited"])]
    if r["cited_off_list"]:
        lines.append("OFF THE LIST: " + ", ".join(r["cited_off_list"]))
    if r["open_page_called"]:
        lines.append(f"our tool was called with: {r['open_page_url']} "
                     f"({'on the list' if r['open_page_on_list'] else 'NOT on the list'})")
    else:
        lines.append("our tool was NOT called")
    lines.append(f"cost as the service reported it: {r['cost_usd']}")
    return "\n".join(lines)


def sniff(data: bytes) -> str:
    """What kind of file this is, by its first bytes (a name can lie)."""
    if data[:4] == b"%PDF":
        return "pdf"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] == b"PK\x03\x04":
        return "zip"            # a Word file is a zip: file_kind() looks inside
    return "unknown"


def file_kind(path: Path) -> str:
    with path.open("rb") as f:
        kind = sniff(f.read(16))
    if kind == "zip":
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
        except (zipfile.BadZipFile, OSError):
            return "zip"
        if "word/document.xml" in names:
            return "docx"
        if "xl/workbook.xml" in names:
            return "xlsx"
    return kind


READ_PAGE = ("Перепиши весь текст с этой страницы дословно, строка за строкой. Ничего не добавляй и не "
             "исправляй. Если место не читается, напиши [неразборчиво].")


def page_request(model: str, data: bytes) -> dict:
    kind = sniff(data)
    b64 = base64.b64encode(data).decode("ascii")
    if kind == "pdf":       # the name sent is fixed: a real file name may hold a person's name
        part = {"type": "file", "file": {"filename": "page.pdf", "file_data": "data:application/pdf;base64," + b64}}
    elif kind in ("jpeg", "png", "webp"):
        part = {"type": "image_url", "image_url": {"url": f"data:image/{kind};base64,{b64}"}}
    else:
        raise ProbeError(f"this file is '{kind}': give a photo (.jpg, .png) or a PDF")
    return {"model": model, "max_tokens": 6000, "provider": {"data_collection": "deny"},
            "messages": [{"role": "user", "content": [{"type": "text", "text": READ_PAGE}, part]}]}


def check_page(cfg: ClientConfig, path: Path, expect: list[str] | None = None, http=None) -> dict:
    if not path.is_file():
        raise ProbeError(f"no file at {path}")
    data = path.read_bytes()
    if len(data) > MAX_FILE_BYTES:
        raise ProbeError(f"the file is {len(data) // 1_000_000} MB; the check takes up to 15 MB")
    status, answer = _post(page_request(cfg.legal.writer_model, data), http)
    if status != 200:
        return {"ok": False, "kind": sniff(data), "status": status, "error": _error_text(answer)}
    text = (((answer.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    usage = answer.get("usage") or {}
    low = text.casefold()
    return {"ok": bool(text), "kind": sniff(data), "status": 200, "text": text, "chars": len(text),
            "found": {w: w.casefold() in low for w in (expect or [])},
            "prompt_tokens": usage.get("prompt_tokens"), "cost_usd": usage.get("cost")}


def legal_dir(cfg: ClientConfig) -> Path:
    """The legal folder sits next to the data folder (in Docker: /data/local/legal)."""
    return cfg.data_dir.parent / "legal"


_DOCX_PARTS = {
    "[Content_Types].xml":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType='
        '"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
    "_rels/.rels":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type='
        '"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>',
    "word/document.xml":
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        '<w:p><w:r><w:t>Проверка доставки файла. Если вы читаете это в Word, файл дошёл целым.</w:t></w:r></w:p>'
        '</w:body></w:document>',
}


def write_probe_docx(cfg: ClientConfig) -> Path:
    """A one-line Word file made with the standard library, to test delivery before the real builder exists."""
    folder = legal_dir(cfg) / "probe"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "proverka.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, xml in _DOCX_PARTS.items():
            z.writestr(name, xml)
    return path


def describe_incoming(path: str, allowed_roots: list[Path]) -> dict:
    """Can this process read the file Hermes saved, and what kind is it? Returns no content."""
    try:
        p = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return {"ok": False, "reason": "this is not a usable path"}
    roots = [r.resolve() for r in allowed_roots]
    if not any(p == r or r in p.parents for r in roots):
        return {"ok": False, "reason": "the path is outside the folders this tool may read",
                "allowed": [str(r) for r in roots]}
    if not p.is_file():
        return {"ok": False, "reason": "no file at this path"}
    try:
        kind = file_kind(p)
    except OSError as e:
        return {"ok": False, "reason": f"the file is there but cannot be read ({type(e).__name__})"}
    return {"ok": True, "kind": kind, "bytes": p.stat().st_size, "folder": str(p.parent)}
