"""Operator commands (never exposed to the agent).

  secretary-ops init-sheet             create tabs, headers and _meta in the configured sheet
  secretary-ops sheet-test             write one test task, read it back, mark it dropped
  secretary-ops yclients-check         list locations' staff and pull one day of bookings (live)
  secretary-ops import-check           browser mode: check the collector's files in the import folder
  secretary-ops finance-refused        acceptance 7: the YCLIENTS user must be refused finance data
  secretary-ops fixture-check          acceptance 5: compare a computed monthly report to a CSV
  secretary-ops pii-scan <dir>         acceptance 6: search run traces for phone numbers / names
  secretary-ops competitors-probe      test tour: what each map service really returns for one address
  secretary-ops legal-probe <check>    legal step 0: sources | search | page (docs/LEGAL.md)
  secretary-ops legal-spend            legal support: calls, tokens, cached share and cost
  secretary-ops legal-jobs             legal support: one line per job, numbers only; --show L-0001 prints one answer
  secretary-ops legal-replay           legal dry run: prepared drafts through the checks and the examiner
  secretary-ops cards                  knowledge cards: one line per card; --show "Name" prints one card
  secretary-ops cards-check            knowledge cards: is the folder readable, is the owner known, can writes work
  secretary-ops cards-import           knowledge cards: load cards the operator reviewed (--file, --dry-run)
  secretary-ops cards-ask              knowledge cards: queue questions the assistant will ask the owner (--file, --dry-run)
  secretary-ops cards-questions        knowledge cards: the questions and what the owner answered
  secretary-ops stats                  task-store success measures

Run as root (`docker compose exec` does), these commands first switch to the user
that owns the data folder. Otherwise the first `sheet-test` would create tasks.db
owned by root and the assistant, which runs as an ordinary user, could no longer
write to it.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

from .config import load_config
from .sheets import open_workbook


def drop_privileges(data_dir: Path) -> None:
    """When started as root, become the owner of the data folder before touching any file in it."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    st = data_dir.stat()
    if st.st_uid == 0:
        parent = data_dir.parent.stat()
        if parent.st_uid == 0:
            return  # everything here is root's (a development machine): nothing to protect
        os.chown(data_dir, parent.st_uid, parent.st_gid)  # we just created it as root: hand it over
        st = parent
    os.setgroups([])
    os.setgid(st.st_gid)
    os.setuid(st.st_uid)
    os.environ["HOME"] = str(data_dir)  # root's HOME is no longer writable


def _engine(cfg, mode=None):
    from .yclients.reports import ReportEngine
    from .yclients.source import make_source
    y = cfg.yclients
    return ReportEngine(cfg, make_source(mode or y.mode, y.base_url, y.timeout_s, y.page_size))


def cmd_init_sheet(cfg, a):
    if not cfg.sheet_id:
        sys.exit("SECRETARY_SHEET_ID is not set")
    open_workbook(cfg.sheet_id, cfg.google_key_path).ensure_layout()
    print("ok: tabs and headers are in place")


def cmd_sheet_test(cfg, a):
    from .tasks.store import TaskStore
    if not cfg.sheet_id:
        sys.exit("SECRETARY_SHEET_ID is not set")
    s = TaskStore(cfg, open_workbook(cfg.sheet_id, cfg.google_key_path))
    (t,) = s.add_tasks([{"text": "ТЕСТ: проверка связи, удалить"}])
    print("written:", t.id, "sheet:", s.sheet_status)
    s.update_task(t.id, status="dropped")
    print(f"ok: {t.id} marked снята. Delete its row in the sheet by hand after checking.")


def cmd_yclients_check(cfg, a):
    from .yclients.source import make_source
    y = cfg.yclients
    src = make_source("live", y.base_url, y.timeout_s, y.page_size)
    day = date.fromisoformat(a.day) if a.day else cfg.today() - timedelta(days=1)
    for cid, name in y.companies.items():
        staff = src.staff(cid)
        bs = src.bookings(cid, day, day)
        print(f"{cid} {name}: {len(staff)} masters, {len(bs)} bookings on {day}")
        if bs:
            b = bs[0]
            print("   sample (no client data):", b.start, b.length_min, "min, attendance", b.attendance,
                  "online" if b.online else "staff", f"{b.revenue:.0f} RUB", len(b.services), "services")


def cmd_import_check(cfg, a):
    """Browser mode: check every collector file and print a totals-only summary. Exit 1 if any file is refused."""
    from .yclients import imported
    from .yclients.model import ReportUnavailable
    folder = Path(a.dir) if a.dir else cfg.yclients.import_dir
    files = sorted(folder.glob("weekly-*.json")) + sorted(folder.glob("monthly-*.json"))
    if not files:
        sys.exit(f"no weekly-*.json or monthly-*.json in {folder}")
    if not cfg.yclients.companies:
        sys.exit("yclients.companies in client.yaml is empty: add the branch IDs and names first")
    bad = 0
    for f in files:
        kind, _, key = f.stem.partition("-")
        try:
            if kind == "weekly":
                p = imported.load_weekly(folder, date.fromisoformat(key), cfg.yclients.companies)
                print(f"ok   {f.name}: " + "; ".join(
                    f"{loc}: fill {v['fill_rate']}%, visits {v['visits']}, new {v['new_clients']}, "
                    f"no-shows {v['no_shows']}" for loc, v in p["locations"].items()))
            else:
                p = imported.load_monthly(folder, key, cfg.yclients.companies)
                print(f"ok   {f.name}: {len(p['masters'])} masters in {len(p['locations'])} location(s)")
            for line in p["incomplete"]:
                print("     note:", line)
        except (ReportUnavailable, ValueError) as e:
            bad += 1
            print(f"FAIL {f.name}: {e}")
    if bad:
        sys.exit(1)


def cmd_finance_refused(cfg, a):
    """Acceptance 7. Passes only when every probe was really made and really refused."""
    import httpx
    from .config import env
    y = cfg.yclients
    partner, user = env("YCLIENTS_PARTNER_TOKEN"), env("YCLIENTS_USER_TOKEN")
    if not y.companies:
        sys.exit("no locations configured (yclients.companies in client.yaml): nothing was checked")
    if not partner or not user:
        sys.exit("YCLIENTS tokens are not set: nothing was checked")
    headers = {"Authorization": f"Bearer {partner}, User {user}", "Accept": "application/vnd.yclients.v2+json"}
    results = []
    for cid in y.companies:
        # finance endpoints to probe; adjust after reading the official docs
        for path in (f"/transactions/{cid}", f"/accounts/{cid}", f"/reports/z_report/{cid}"):
            try:
                r = httpx.get(y.base_url + path, headers=headers, timeout=20)
            except httpx.HTTPError as e:
                results.append("inconclusive")
                print(f"{path}: no answer ({type(e).__name__}) -> inconclusive")
                continue
            try:
                body = r.json()
            except ValueError:
                body = None
            if r.status_code in (401, 403) or (isinstance(body, dict) and body.get("success") is False
                                                and r.status_code != 404):
                verdict = "refused (good)"
            elif r.status_code == 404:
                verdict = "inconclusive (no such endpoint: check the path in the API docs)"
            else:
                verdict = "ALLOWED (bad)"
            results.append(verdict.split()[0])
            print(f"{path}: HTTP {r.status_code} -> {verdict}")
    if "ALLOWED" in results:
        sys.exit("FAIL: the YCLIENTS user can read finance data")
    if "inconclusive" in results:
        sys.exit("NOT PROVEN: some probes did not reach a finance endpoint; fix the paths and run again")
    print("ok: every finance probe was refused")


def cmd_fixture_check(cfg, a):
    from .yclients.metrics import compare_to_fixture
    fixture = {}
    for r in csv.DictReader(open(a.csv, encoding="utf-8")):
        fixture[r["master"]] = {"return_rate": float(r["return_rate"]), "fill_rate": float(r["fill_rate"]),
                                "average_check": float(r["average_check"]), "new_clients": int(r["new_clients"])}
    p = _engine(cfg).monthly(a.month, refresh=True)
    if not p.get("available"):
        sys.exit(f"report unavailable: {p.get('reason')}")
    computed = {r["master"]: r for r in p["masters"]}
    problems = compare_to_fixture(computed, fixture)
    print(json.dumps({k: {kk: computed.get(k, {}).get(kk) for kk in fixture[k]} for k in fixture},
                     ensure_ascii=False, indent=1))
    if problems:
        print("MISMATCHES:\n  " + "\n  ".join(problems))
        sys.exit(1)
    print("ok: within tolerances")


PHONE = re.compile(r"(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}")


def cmd_pii_scan(cfg, a):
    names = [n.strip() for n in open(a.names, encoding="utf-8")] if a.names else []
    hits = 0
    for p in Path(a.dir).rglob("*"):
        if not p.is_file() or p.stat().st_size > 50_000_000:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in PHONE.finditer(text):
            hits += 1
            print(f"{p}: phone-like {m.group(0)!r}")
        for n in names:
            if n and n in text:
                hits += 1
                print(f"{p}: client name {n!r}")
    print("ok: nothing found" if not hits else f"{hits} hit(s) — review above (the owner's own words may contain numbers)")
    sys.exit(1 if hits else 0)


def cmd_competitors_probe(cfg, a):
    """Test tour of the map services with the real keys. Prints field names and counts, then the report."""
    import re
    from .competitors.finder import DGIS_URL, YANDEX_URL, Finder, FinderError
    f = Finder(cfg)
    where = a.where or next(iter(cfg.competitors.branches), "")
    if not where:
        sys.exit("give --where '<branch name or full address>' (no branches are set in client.yaml)")
    address = next((v for k, v in cfg.competitors.branches.items() if k.casefold() == where.casefold()), where)
    wanted = re.compile(r"rating|review|score|price|cost|стоим|цен", re.I)

    def keys(node, path="", found=None):
        found = set() if found is None else found
        if isinstance(node, dict):
            for k, v in node.items():
                found.add(f"{path}{k}"); keys(v, f"{path}{k}.", found)
        elif isinstance(node, list) and node:
            keys(node[0], path, found)
        return found

    def show(name, key, geocode, url, params, first):
        print(f"\n== {name} ==")
        if not key:
            print("key: not set, source is off"); return None
        try:
            centre = geocode(address)
            data = f._get(url, params(centre), name)
        except FinderError as e:
            print(f"FAILED: {e}"); return None
        items = first(data)
        print(f"address found: yes · places in the first page: {len(items)}")
        if items:
            ks = sorted(keys(items[0]))
            print("fields of one place:", ", ".join(ks))
            hit = [k for k in ks if wanted.search(k)]
            print("rating / review / price fields:", ", ".join(hit) if hit else "NONE")
        return centre

    show("Yandex", f.yandex_key, f.yandex_geocode, YANDEX_URL,
         lambda c: {"apikey": f.yandex_key, "text": cfg.competitors.category, "type": "biz", "lang": "ru_RU",
                    "ll": f"{c[1]},{c[0]}", "spn": "0.03,0.02", "rspn": 1, "results": 10},
         lambda d: d.get("features") or [])
    show("2GIS", f.dgis_key, f.dgis_geocode, DGIS_URL,
         lambda c: {"key": f.dgis_key, "q": cfg.competitors.category, "point": f"{c[1]},{c[0]}", "radius": a.radius,
                    "type": "branch", "page_size": 10, "fields": "items.point,items.reviews,items.address_name"},
         lambda d: (d.get("result") or {}).get("items") or [])
    r = f.find(where, a.radius)
    print("\n== the report the owner would get ==")
    print(r["text"] if r.get("ok") else f"NO REPORT: {r.get('reason')}")
    if r.get("ok"):
        rated = sum(1 for c in r["competitors"] if c["rating"] is not None)
        print(f"\nshown: {len(r['competitors'])} of {r['found']} · with a rating: {rated}")


def cmd_legal_probe(cfg, a):
    """Legal step 0: the three checks that need no Telegram. The other three are in docs/LEGAL.md."""
    from .legal import probe
    try:
        if a.what == "sources":
            if a.url:           # pages the operator named, each with the words that must be on it
                words = (a.expect or []) + [""] * len(a.url)
                rows = [probe.check_source(probe.Target("?", re.sub(r"^https?://([^/]+).*", r"\1", u), u, w))
                        for u, w in zip(a.url, words)]
                print(probe.format_sources(rows, summary=False))
            else:
                print(f"opening {len(probe.TARGETS)} pages at once; this takes up to a minute ...", flush=True)
                print(probe.format_sources(probe.check_sources()))
        elif a.what == "search":
            print("asking the writer model; this can take a minute or two ...", flush=True)
            print(probe.format_search(probe.check_search(cfg, a.engine)))
        else:
            if not a.file:
                sys.exit("give --file <path of a photo or a PDF inside the container>")
            print("sending the page to the writer model; this can take a minute or two ...", flush=True)
            r = probe.check_page(cfg, Path(a.file), a.expect)
            if not r["ok"]:
                sys.exit(f"NOT READ: HTTP {r['status']}: {r.get('error', 'the model returned no text')}")
            print(f"file kind: {r['kind']} · characters read: {r['chars']} · prompt tokens: {r['prompt_tokens']} "
                  f"· cost: {r['cost_usd']}")
            for word, found in r["found"].items():
                print(f"   {'found  ' if found else 'MISSING'} {word}")
            print("\n== what the model read ==\n" + r["text"])
    except probe.ProbeError as e:
        sys.exit(str(e))
    except KeyboardInterrupt:
        sys.exit("\nstopped with Ctrl+C before the check finished; nothing was changed")


def cmd_legal_spend(cfg, a):
    """What legal support cost: totals as the model service reported them. No text is stored."""
    from .legal.llm import Models
    print(json.dumps(Models(cfg).spend(a.days), ensure_ascii=False, indent=1))


def cmd_legal_jobs(cfg, a):
    """One line per legal job: time, calls, cost and what the checks found. Never the question or the answer."""
    from .legal.jobs import Jobs
    jobs = Jobs(cfg)
    if a.show:                  # the stored answer, to compare with what the bot sent to the chat
        job = jobs.get(a.show)
        if not job:
            sys.exit(f"there is no legal job {a.show!r}")
        print(job["text"] or f"(no text: status {job['status']}" + (f", {job['error']}" if job["error"] else "") + ")")
        return
    rows = jobs.recent(a.days)
    if not rows:
        print(f"no legal jobs in the last {a.days} days")
        return
    print(f"{'job':7} {'created':16} {'status':8} {'asked':>5} {'sec':>5} {'calls':>5} {'cost $':>7} {'cached':>6} "
          f"{'pages':>5} {'objections':>10} {'failed src':>10}  note")
    for r in rows:
        u = r["usage"]
        cached = f"{100 * u.get('cached_tokens', 0) / u['prompt_tokens']:.0f}%" if u.get("prompt_tokens") else "-"
        objections = f"{u['serious_objections']} of {u['objections']}" if "objections" in u else "-"
        note = r["error"] if r["status"] == "failed" else ("" if r["delivered"] or r["status"] != "done" else "not picked up yet")
        print(f"{r['id']:7} {r['created_at'][:16]:16} {r['status']:8} {r['rounds']:>5} {u.get('seconds', '-'):>5} "
              f"{u.get('calls', '-'):>5} {u.get('cost_usd', '-'):>7} {cached:>6} {u.get('pages_opened', '-'):>5} "
              f"{objections:>10} {u.get('failed_sources', '-'):>10}  {note}")
    print("\nasked = rounds of clarifying questions · objections = serious of all · cached = share of prompt tokens")


def cmd_legal_replay(cfg, a):
    """Dry run: prepared drafts go through the code checks and the examiner. The writer model is not called."""
    from .legal.llm import LLMError
    from .legal.pipeline import Pipeline
    try:
        drafts = json.loads(Path(a.file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        sys.exit(f"cannot read the drafts file: {e}")
    drafts = [d for d in (drafts if isinstance(drafts, list) else [drafts]) if isinstance(d, dict)]
    if a.only:
        drafts = [d for d in drafts if str(d.get("id")) in a.only]
    if not drafts:
        sys.exit("no drafts to check")
    pipeline, total = Pipeline(cfg), 0.0
    try:
        for d in drafts:
            name = str(d.get("id") or "?")
            print(f"\n== {name} ==", flush=True)
            try:
                r = pipeline.replay(d, job=f"replay-{name}", examine=not a.no_examiner)
            except LLMError as e:
                print(f"   NOT CHECKED: {e}")
                continue
            total += r["usage"]["cost_usd"]
            print(f"   sources: {len(d.get('sources') or [])} · failed the code check: {len(r['failed'])} "
                  f"· pages not opened: {len(r['unopened'])}")
            for u in r["unopened"]:
                print(f"   NOT OPENED [{u['n']}] {u['url']}: {u['error']}")
            for f in r["failed"]:
                print(f"   FAILED   {f['problem']}")
            if r["closed"]:
                print("   CLOSED   no source passed the check: the skill would send nothing")
            if r["odd"]:
                print(f"   numbers not from the task or a page: {'; '.join(r['odd'])}")
            if a.no_examiner:
                print("   examiner: skipped")
            else:
                print(f"   examiner: {len(r['objections'])} objection(s) · cost ${r['usage']['cost_usd']}")
                for o in r["objections"]:
                    print(f"   {o['severity'].upper():8} {o['point']}")
            if a.show_text:
                print("\n" + r["text"])
    except KeyboardInterrupt:
        sys.exit("\nstopped with Ctrl+C; the drafts checked so far are printed above")
    print(f"\ndrafts: {len(drafts)} · examiner cost in total: ${total:.2f}")


def cmd_stats(cfg, a):
    from .tasks.store import TaskStore
    wb = open_workbook(cfg.sheet_id, cfg.google_key_path) if cfg.sheet_id else None
    print(json.dumps(TaskStore(cfg, wb).stats(a.days), ensure_ascii=False, indent=1))


def cmd_cards(cfg, a):
    """One line per card, or one card in full. Shown on the operator's terminal only."""
    from .cards.store import CardError, Vault
    v = Vault(cfg)
    if a.show:
        try:
            card = v.one(a.show)
        except CardError as e:
            sys.exit(str(e))
        print(card.render())
        return
    cards = sorted(v.all(), key=lambda c: (c.kind, c.title))
    if not cards:
        print(f"no cards yet in {v.root}")
    for c in cards:
        print(f"{c.kind:8} {c.updated:%Y-%m-%d} {sum(1 for f in c.facts if not f.struck):>3} facts  {c.title}  ({c.description[:60]})")
    for path, why in v.unreadable:
        print(f"UNREADABLE {path}: {why}")


def cmd_cards_check(cfg, a):
    """Can a fact be written when the owner states one? Prints no IDs and no card text."""
    from .cards import who
    from .cards.store import KINDS, Vault
    from .config import _hermes_home
    v = Vault(cfg)
    cards, ok = v.all(), True
    print(f"vault folder:        {v.root}")
    print("cards:               " + ", ".join(f"{sum(1 for c in cards if c.kind == k)} {k}" for k in KINDS))
    for path, why in v.unreadable:
        ok = False
        print(f"UNREADABLE           {path}: {why}")
    owner = who.owner_id()
    print(f"owner's ID:          {'set' if owner else 'NOT SET (TELEGRAM_HOME_CHANNEL or SECRETARY_OWNER_ID)'}")
    db = _hermes_home() / "state.db"
    print(f"message store:       {'found' if db.exists() else 'NOT FOUND'} ({db})")
    age = None
    try:
        age = who.last_owner_message_age(db)
    except Exception as e:
        print(f"message store:       cannot be read ({type(e).__name__}: {e})")
    if age is None:
        ok = False
        print("owner's last message: none found under this ID. Writes will be refused until the ID matches his chat.")
    else:
        print(f"owner's last message: {age / 3600:.1f} hours ago")
    print("RESULT: " + ("facts the owner states can be written" if ok and owner else "NOT READY, see the lines above"))
    if not (ok and owner):
        sys.exit(1)


def cmd_cards_import(cfg, a):
    """Load cards from a JSON file the operator has reviewed. Existing cards get only the facts they lack."""
    from .cards.store import CardError, Vault
    from .sheets import parse_date
    data = json.loads(Path(a.file).read_text(encoding="utf-8"))
    v = Vault(cfg)
    made = added = skipped = 0
    cards, was_there = [], {}
    for c in data.get("cards", []):             # every card first, so a fact can link to a card further down the file
        was_there[c["title"]] = bool(v.lookup(c["title"]))
        if not was_there[c["title"]] and not a.dry_run:
            try:
                made += v.create(c["title"], c.get("kind", ""), c.get("about", ""), c.get("other_names"))
            except CardError as e:
                skipped += 1
                print(f"SKIPPED {c['title']}: {e}")
                continue
        elif not was_there[c["title"]] and not c.get("facts"):
            print(f"NEW    {c['title']}: (no facts yet)")
        cards.append(c)
    for c in cards:
        exists = was_there[c["title"]]
        for i, f in enumerate(c.get("facts") or []):
            day = parse_date(f.get("date"))
            source = f.get("source") or "источник: загружено оператором"
            if a.dry_run:
                print(f"{'add to' if exists or i else 'NEW   '} {c['title']}: {f['text'][:80]}")
                continue
            try:
                r = v.add_fact(c["title"], f["text"], source, kind=c.get("kind", ""), description=c.get("about", ""),
                               aliases=c.get("other_names"), links=f.get("links"), new_card=True, day=day)
            except CardError as e:
                skipped += 1
                print(f"SKIPPED {c['title']}: {e}")
                continue
            added += not r.get("already_there")
            skipped += bool(r.get("already_there"))
    if not a.dry_run:
        print(f"cards created: {made}, facts added: {added}, skipped: {skipped}")


def cmd_cards_ask(cfg, a):
    """Queue questions for the owner from a JSON file. A question already queued or answered is not added again."""
    from .cards.questions import Questions
    from .cards.store import CardError, Vault
    data = json.loads(Path(a.file).read_text(encoding="utf-8"))
    q = Questions(cfg, Vault(cfg))
    added = 0
    for item in data.get("questions", []):
        if a.dry_run:
            print(f"- {item['text']}" + (f"   [on yes: {len(item['on_yes'])} prepared facts]" if item.get("on_yes") else ""))
            continue
        try:
            added += q.add(item["text"], item.get("card", ""), item.get("on_yes")) is not None
        except CardError as e:
            print(f"SKIPPED {item.get('text', '')[:60]!r}: {e}")
    if not a.dry_run:
        print(f"questions added: {added}; waiting for the owner now: {q.open_count()}")


def cmd_cards_questions(cfg, a):
    """Every question, its state and the owner's answer in his own words."""
    from .cards.questions import Questions
    from .cards.store import Vault
    rows = Questions(cfg, Vault(cfg)).all()
    if not rows:
        print("no questions queued")
    for r in rows:
        state = r["status"] if r["status"] != "open" else ("asked, no answer yet" if r["asked_at"] else "not asked yet")
        print(f"{r['id']:>3} [{state}] {r['text']}")
        if r["answer"]:
            print(f"      {r['answered_at']} {r['verdict']}: «{r['answer']}»")


def main() -> None:
    ap = argparse.ArgumentParser(prog="secretary-ops")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-sheet")
    sub.add_parser("sheet-test")
    p = sub.add_parser("yclients-check"); p.add_argument("--day")
    sub.add_parser("finance-refused")
    p = sub.add_parser("import-check"); p.add_argument("--dir")
    p = sub.add_parser("fixture-check"); p.add_argument("--month", required=True); p.add_argument("--csv", required=True)
    p = sub.add_parser("pii-scan"); p.add_argument("dir"); p.add_argument("--names")
    p = sub.add_parser("competitors-probe"); p.add_argument("--where"); p.add_argument("--radius", type=int, default=1000)
    p = sub.add_parser("legal-probe"); p.add_argument("what", choices=["sources", "search", "page"])
    p.add_argument("--url", action="append"); p.add_argument("--expect", action="append")
    p.add_argument("--engine", default="auto"); p.add_argument("--file")
    p = sub.add_parser("legal-spend"); p.add_argument("--days", type=int, default=30)
    p = sub.add_parser("legal-jobs"); p.add_argument("--days", type=int, default=30); p.add_argument("--show")
    p = sub.add_parser("legal-replay"); p.add_argument("--file", required=True)
    p.add_argument("--only", action="append"); p.add_argument("--no-examiner", action="store_true")
    p.add_argument("--show-text", action="store_true")
    p = sub.add_parser("cards"); p.add_argument("--show")
    sub.add_parser("cards-check")
    p = sub.add_parser("cards-import"); p.add_argument("--file", required=True); p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("cards-ask"); p.add_argument("--file", required=True); p.add_argument("--dry-run", action="store_true")
    sub.add_parser("cards-questions")
    p = sub.add_parser("stats"); p.add_argument("--days", type=int, default=30)
    a = ap.parse_args()
    cfg = load_config()
    drop_privileges(cfg.data_dir)
    {"init-sheet": cmd_init_sheet, "sheet-test": cmd_sheet_test, "yclients-check": cmd_yclients_check,
     "finance-refused": cmd_finance_refused, "import-check": cmd_import_check, "fixture-check": cmd_fixture_check,
     "pii-scan": cmd_pii_scan, "competitors-probe": cmd_competitors_probe, "legal-probe": cmd_legal_probe,
     "legal-spend": cmd_legal_spend, "legal-jobs": cmd_legal_jobs, "legal-replay": cmd_legal_replay,
     "cards": cmd_cards, "cards-check": cmd_cards_check, "cards-import": cmd_cards_import,
     "cards-ask": cmd_cards_ask, "cards-questions": cmd_cards_questions,
     "stats": cmd_stats}[a.cmd](cfg, a)


if __name__ == "__main__":
    main()
