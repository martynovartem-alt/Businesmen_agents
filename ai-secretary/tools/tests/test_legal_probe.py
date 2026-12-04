"""Step 0 of legal support: the checks, run against a stand-in web and a stand-in model service."""
import asyncio
import json
import zipfile

import httpx
import pytest

from secretary_tools.legal import probe, server
from secretary_tools.legal.probe import ProbeError, Target

PAGE = "<html><head><title>ГК</title><script>var x='Статья 1';</script></head><body><h1>Статья 617</h1>" \
       "<p>Переход права собственности (ред. от 24.06.2025)</p></body></html>"


def web(pages):
    """A stand-in web: `pages` maps an address to (status, body bytes, headers). Anything else has no route."""
    def handle(request):
        hit = pages.get(str(request.url))
        if hit is None:
            raise httpx.ConnectError("no route", request=request)
        status, body, headers = hit
        return httpx.Response(status, content=body, headers=headers)
    return httpx.Client(transport=httpx.MockTransport(handle), follow_redirects=True)


def model_service(status, body, seen):
    def handle(request):
        seen.append(json.loads(request.content))
        seen[-1]["_auth"] = request.headers.get("authorization")
        return httpx.Response(status, json=body)
    return httpx.Client(transport=httpx.MockTransport(handle))


@pytest.fixture
def lcfg(cfg, tmp_path, monkeypatch):
    cfg.data_dir = tmp_path / "data"          # so the legal folder is tmp_path/legal, inside this test's folder
    cfg.data_dir.mkdir()
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    return cfg


def one(url, status, body, headers=None, expect="Статья 617"):
    return probe.check_source(Target("B", "site.ru", url, expect), web({url: (status, body, headers or {})}))


def test_a_readable_page_is_reported_with_its_edition_date():
    r = one("https://site.ru/a", 200, PAGE.encode("utf-8"), {"content-type": "text/html; charset=utf-8"})
    assert r["verdict"] == "text readable" and r["edition"] == "24.06.2025" and r["status"] == 200
    assert "var x" not in probe.visible_text(PAGE)            # script text is not page text


def test_a_windows_1251_page_that_does_not_say_so_is_still_read():
    r = one("https://site.ru/b", 200, PAGE.encode("cp1251"), {"content-type": "text/html"})
    assert r["verdict"] == "text readable" and r["edition"] == "24.06.2025"


@pytest.mark.parametrize("status,body,verdict", [
    (200, "<html>Пройдите проверку: captcha</html>", "answers with a block page"),
    (200, "<html>Главная страница</html>", "answers, expected words not found"),
    (403, "<html>Forbidden</html>", "refused (HTTP 403)"),
])
def test_a_page_without_the_text_is_never_called_readable(status, body, verdict):
    assert one("https://site.ru/c", status, body.encode("utf-8"))["verdict"] == verdict


def test_a_site_that_does_not_answer_and_a_site_checked_only_for_an_answer():
    gone = probe.check_source(Target("A", "gone.ru", "https://gone.ru/", "x"), web({}))
    assert gone["verdict"] == "no answer (ConnectError)" and gone["status"] is None
    up = probe.check_source(Target("A", "up.ru", "https://up.ru/"), web({"https://up.ru/": (200, b"<p>ok</p>", {})}))
    assert up["verdict"] == "answers (text not checked)"

    def untrusted(request):
        raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer", request=request)
    tls = probe.check_source(Target("A", "gov.ru", "https://gov.ru/"),
                             httpx.Client(transport=httpx.MockTransport(untrusted)))
    assert tls["verdict"] == "no answer (its certificate is not trusted by this machine)"


def test_all_pages_are_opened_at_once_and_reported_in_the_order_of_the_list():
    extra = Target("?", "extra.ru", "https://extra.ru/x", "Статья 617")
    rows = probe.check_sources(web({"https://extra.ru/x": (200, PAGE.encode("utf-8"), {})}), [extra])
    assert [r["site"] for r in rows] == [t.site for t in probe.TARGETS] + ["extra.ru"]
    assert rows[-1]["verdict"] == "text readable"
    assert all(r["verdict"] == "no answer (ConnectError)" for r in rows[:-1])   # the stand-in web has no such pages


def test_the_summary_says_stop_when_no_reference_system_is_readable():
    rows = [{"tier": "A", "site": "vsrf.ru", "status": 200, "chars": 9, "seconds": 0.1, "edition": None,
             "verdict": "text readable"},
            {"tier": "B", "site": "consultant.ru", "status": 403, "chars": 0, "seconds": 0.1, "edition": None,
             "verdict": "refused (HTTP 403)"}]
    text = probe.format_sources(rows)
    assert "official sites with readable text:   vsrf.ru" in text and "STOP" in text
    rows[1]["verdict"] = "text readable"
    assert "STOP" not in probe.format_sources(rows)


def test_only_real_hosts_of_a_listed_site_count_as_on_the_list():
    sites = ["consultant.ru", "garant.ru"]
    assert probe.on_list("https://base.garant.ru/10164072/", sites)
    assert probe.on_list("http://consultant.ru/x", sites)
    assert not probe.on_list("https://evilconsultant.ru/x", sites)
    assert not probe.on_list("https://consultant.ru.evil.com/x", sites)


def test_the_search_request_carries_search_and_our_own_tool_together(lcfg):
    lcfg.legal.extra_sites = ["example-law.ru"]
    seen = []
    answer = {"choices": [{"message": {
        "content": "", "annotations": [{"type": "url_citation", "url_citation": {"url": "https://www.consultant.ru/a"}},
                                       {"type": "url_citation", "url_citation": {"url": "https://blog.example.com/b"}}],
        "tool_calls": [{"function": {"name": "open_page", "arguments": '{"url": "https://www.consultant.ru/a"}'}}]}}],
        "usage": {"cost": 0.04, "server_tool_use": {"web_search_requests": 1}}}
    r = probe.check_search(lcfg, "exa", model_service(200, answer, seen))
    sent = seen[0]
    assert sent["model"] == "anthropic/claude-fable-5.2" and sent["_auth"] == "Bearer sk-or-test"
    assert sent["provider"] == {"data_collection": "deny"}
    search, own = sent["tools"]
    assert search["type"] == "openrouter:web_search" and search["parameters"]["engine"] == "exa"
    assert "consultant.ru" in search["parameters"]["allowed_domains"]
    assert "example-law.ru" in search["parameters"]["allowed_domains"]
    assert own["type"] == "function" and own["function"]["name"] == "open_page"
    assert r["accepted"] and r["searches"] == 1 and r["open_page_called"] and r["open_page_on_list"]
    assert r["cited_off_list"] == ["https://blog.example.com/b"]
    assert "OFF THE LIST" in probe.format_search(r)


def test_a_refused_search_request_is_reported_with_the_service_message(lcfg):
    r = probe.check_search(lcfg, "auto", model_service(400, {"error": {"message": "tools not supported"}}, []))
    assert r["accepted"] is False and r["status"] == 400 and r["error"] == "tools not supported"
    assert "REFUSED: HTTP 400: tools not supported" in probe.format_search(r)


def test_no_key_means_no_request_at_all(lcfg, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    seen = []
    with pytest.raises(ProbeError):
        probe.check_search(lcfg, "auto", model_service(200, {}, seen))
    assert seen == []


def test_a_photo_goes_as_an_image_and_a_pdf_as_a_file_under_a_fixed_name():
    photo = probe.page_request("m", b"\xff\xd8\xff\xe0 jpeg bytes")["messages"][0]["content"][1]
    assert photo["type"] == "image_url" and photo["image_url"]["url"].startswith("data:image/jpeg;base64,")
    pdf = probe.page_request("m", b"%PDF-1.7 bytes")["messages"][0]["content"][1]
    assert pdf["type"] == "file" and pdf["file"]["filename"] == "page.pdf"
    assert pdf["file"]["file_data"].startswith("data:application/pdf;base64,")
    with pytest.raises(ProbeError):
        probe.page_request("m", b"PK\x03\x04 a word file")


def test_reading_a_page_reports_the_words_that_were_and_were_not_found(lcfg, tmp_path):
    f = tmp_path / "page.jpg"
    f.write_bytes(b"\xff\xd8\xff\xe0 jpeg bytes")
    answer = {"choices": [{"message": {"content": "ДОГОВОР АРЕНДЫ нежилого помещения"}}],
              "usage": {"prompt_tokens": 1600, "cost": 0.02}}
    r = probe.check_page(lcfg, f, ["договор аренды", "поставки"], model_service(200, answer, []))
    assert r["ok"] and r["kind"] == "jpeg" and r["found"] == {"договор аренды": True, "поставки": False}
    bad = probe.check_page(lcfg, f, None, model_service(413, {"error": "too large"}, []))
    assert bad["ok"] is False and bad["status"] == 413 and bad["error"] == "too large"
    with pytest.raises(ProbeError):
        probe.check_page(lcfg, tmp_path / "missing.jpg")


def test_the_probe_word_file_is_a_real_word_file_in_the_legal_folder(lcfg, tmp_path):
    path = probe.write_probe_docx(lcfg)
    assert path == tmp_path / "legal" / "probe" / "proverka.docx"
    with zipfile.ZipFile(path) as z:
        assert {"[Content_Types].xml", "_rels/.rels", "word/document.xml"} <= set(z.namelist())
        assert "Проверка доставки файла" in z.read("word/document.xml").decode("utf-8")
    assert probe.file_kind(path) == "docx"


def test_an_incoming_file_is_described_only_inside_the_allowed_folders(lcfg, tmp_path):
    cache = tmp_path / "cache" / "documents"
    cache.mkdir(parents=True)
    (cache / "1_2_dogovor.pdf").write_bytes(b"%PDF-1.7 secret text of the contract")
    ok = probe.describe_incoming(str(cache / "1_2_dogovor.pdf"), [tmp_path / "cache"])
    assert ok == {"ok": True, "kind": "pdf", "bytes": 36, "folder": str(cache.resolve())}
    assert "secret" not in json.dumps(ok)                       # the kind and the size, never the content
    outside = tmp_path / "secrets.env"
    outside.write_text("TOKEN=1")
    assert probe.describe_incoming(str(outside), [tmp_path / "cache"])["ok"] is False
    assert probe.describe_incoming(str(cache / "none.pdf"), [tmp_path / "cache"])["reason"] == "no file at this path"


def test_the_wait_tool_is_bounded_and_does_not_block_the_server(monkeypatch):
    assert [server.clamp_wait(x) for x in (-5, 0, 420, 99999, "abc")] == [1, 1, 420, 1500, 60]
    slept = []

    async def fake_sleep(n):
        slept.append(n)
    monkeypatch.setattr(server.asyncio, "sleep", fake_sleep)
    r = asyncio.run(server.legal_probe_wait(99999))
    assert slept == [1500] and r["ok"] and r["waited_seconds"] == 1500


def test_the_file_tool_returns_the_attach_line_for_the_chat(lcfg, monkeypatch):
    monkeypatch.setattr(server, "load_config", lambda: lcfg)
    r = server.legal_probe_file("media")
    assert r["attach"] == "MEDIA:" + r["path"] and r["path"].endswith("/legal/probe/proverka.docx")
    assert "`attach`" in r["instruction"]
    assert "`path`" in server.legal_probe_file("path")["instruction"]
