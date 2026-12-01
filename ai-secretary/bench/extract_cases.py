#!/usr/bin/env python3
"""Turn a snapshot of the assistant's data into a table of candidate benchmark cases.

One row per thing somebody asked for (a message in Telegram) and per scheduled run. The row shows
what came in, which tools the assistant called and what it answered. The label columns on the right
are filled in by a person: the goal, whether it was completed, and if not, the failure class.

    python extract_cases.py --snapshot ../../benchmark/raw/data --out ../../benchmark/cases.xlsx \\
        --owner <owner's Telegram ID> --operator <operator's Telegram ID>

Run it again on a newer snapshot with the same --out: rows already labelled keep their labels,
new rows are added below. The snapshot and the table hold the client's real messages. Keep both
out of the repository.

Needs openpyxl (pip install openpyxl). Reads the snapshot only; changes nothing in it.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

GOALS = ["Записать задачи", "Отметить сделанным", "Перенести", "Снять задачу", "Исправить запись",
         "Записать обещание другого человека", "Показать задачи на день", "Показать, что висит",
         "Разобрать вечерний список по номерам", "Сохранить ежедневный результат", "Сводный результат за день",
         "Сводка за неделю или месяц", "Творческая сессия", "Найти конкурентов", "Утренний план (по расписанию)", "Итог дня (по расписанию)",
         "Вопрос без данных: не выдумывать", "Разговор, не задача", "Другое"]
COMPLETED = ["да", "нет", "частично"]
FAILURES = ["Распознавание речи", "Понимание", "Поиск задачи", "Вызов инструмента", "Выдумал (grounding)",
            "Нарушил правило", "Инфраструктура"]
YESNO = ["да", "нет"]

AUTO = ["case_id", "Когда (Москва)", "Кто", "Чат", "Вход", "Что пришло", "Аудио", "Инструменты",
        "Ответ ассистента", "Модель"]
LABELS = [("Цель", GOALS), ("Выполнено", COMPLETED), ("Класс ошибки", FAILURES),
          ("Что было сказано на самом деле (для голоса)", None), ("Как было бы правильно", None),
          ("Критично", YESNO), ("Брать в бенчмарк", YESNO), ("Заметки", None)]
MSK = timezone(timedelta(hours=3))
_WRAP = re.compile(r"^<untrusted_tool_result[^>]*>\s*(?:The following content.*?\n\n)?", re.S)
_AUDIO = re.compile(r"audio_[0-9a-f]+\.(?:ogg|oga|wav|mp3|m4a)")


def short(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def tool_line(call: dict, result: str | None) -> str:
    fn = call.get("function", {})
    name = fn.get("name", "?").replace("mcp__tasks__", "").replace("mcp__booking_reports__", "")
    try:
        args = json.loads(fn.get("arguments") or "{}")
        args.pop("source_message", None)                    # the incoming text is already in its own column
        args = json.dumps(args, ensure_ascii=False)
    except ValueError:
        args = fn.get("arguments", "")
    line = f"{name}({short(args, 300)})"
    if result is not None:
        line += " → " + short(_WRAP.sub("", result).replace("</untrusted_tool_result>", ""), 220)
    return line


def audio_index(snapshot: Path) -> list[tuple[datetime, str]]:
    """Kept copies are named YYYYMMDD-HHMMSS-audio_<id>.<ext> in container time (UTC)."""
    out = []
    for f in (snapshot / "local" / "audio").glob("*-audio_*"):
        try:
            out.append((datetime.strptime(f.name[:15], "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc), f.name))
        except ValueError:
            pass
    return sorted(out)


def find_audio(text: str, at: datetime, kept: list[tuple[datetime, str]]) -> tuple[str, str]:
    """(kind of input, audio file). A transcript arrives as one quoted line."""
    m = _AUDIO.search(text)
    if "could not be transcribed" in text:
        return "голос (не распознан)", m.group(0) if m else ""
    t = text.strip()
    if "[Replying to:" in t:
        t = t.split("]\n", 1)[-1].strip()
    if len(t) > 2 and t[0] == '"' and t[-1] == '"':
        near = [(abs((at - ts).total_seconds()), name) for ts, name in kept if -30 <= (at - ts).total_seconds() <= 180]
        return "голос", min(near)[1] if near else ""
    if "Результат работы за" in text:
        return "отчёт точки", ""
    return "текст", ""


def cases(snapshot: Path, who: dict[str, str]) -> list[dict]:
    db = sqlite3.connect(f"file:{snapshot / 'hermes' / 'state.db'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    kept = audio_index(snapshot)
    rows = []
    for s in db.execute("SELECT id, source, user_id, chat_type, model, title FROM sessions ORDER BY started_at"):
        msgs = db.execute("SELECT id, role, content, tool_calls, tool_call_id, timestamp FROM messages "
                          "WHERE session_id=? ORDER BY id", (s["id"],)).fetchall()
        results = {m["tool_call_id"]: m["content"] for m in msgs if m["role"] == "tool" and m["tool_call_id"]}
        turn = None
        for m in msgs:
            if m["role"] == "user":
                at = datetime.fromtimestamp(float(m["timestamp"]), timezone.utc)
                text = m["content"] or ""
                if s["source"] == "cron":
                    kind, audio, person, chat = "расписание", "", "расписание", short(s["title"], 40)
                else:
                    kind, audio = find_audio(text, at, kept)
                    person = who.get(str(s["user_id"]), f"id {s['user_id']}")
                    chat = "личный" if s["chat_type"] == "dm" else "группа"
                turn = {"case_id": f"{s['id']}#{m['id']}", "Когда (Москва)": at.astimezone(MSK).strftime("%Y-%m-%d %H:%M"),
                        "Кто": person, "Чат": chat, "Вход": kind, "Что пришло": short(text, 1500), "Аудио": audio,
                        "Инструменты": [], "Ответ ассистента": "", "Модель": s["model"] or ""}
                rows.append(turn)
            elif m["role"] == "assistant" and turn is not None:
                for call in json.loads(m["tool_calls"] or "[]"):
                    turn["Инструменты"].append(tool_line(call, results.get(call.get("id"))))
                if (m["content"] or "").strip():
                    turn["Ответ ассистента"] = short(m["content"], 1500)     # the last text of the turn wins
    for r in rows:
        r["Инструменты"] = "\n".join(r["Инструменты"])
    return rows


def write(rows: list[dict], out: Path) -> tuple[int, int]:
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    names = [n for n, _ in LABELS]
    old: dict[str, dict] = {}
    if out.exists():                                       # carry labels over from the previous table
        ws = load_workbook(out)["Кейсы"]
        head = [c.value for c in ws[1]]
        have = {r["case_id"] for r in rows}
        for line in ws.iter_rows(min_row=2, values_only=True):
            rec = dict(zip(head, line))
            if not rec.get("case_id"):
                continue
            if any(rec.get(n) for n in names):
                old[rec["case_id"]] = {n: rec.get(n) for n in names}
            if rec["case_id"] not in have:                 # Hermes has since dropped this conversation: keep the row
                rows.append({k: rec.get(k) or "" for k in AUTO})
        rows.sort(key=lambda r: (r["Когда (Москва)"], r["case_id"]))
    wb = Workbook()
    ws = wb.active
    ws.title = "Кейсы"
    ws.append(AUTO + names)
    for r in rows:
        ws.append([r[k] for k in AUTO] + [old.get(r["case_id"], {}).get(n) for n in names])
    lists = wb.create_sheet("Списки")
    for col, (name, values) in enumerate([x for x in LABELS if x[1]], start=1):
        lists.cell(1, col, name)
        for i, v in enumerate(values, start=2):
            lists.cell(i, col, v)
        letter = lists.cell(1, col).column_letter
        dv = DataValidation(type="list", formula1=f"=Списки!${letter}$2:${letter}${len(values) + 1}", allow_blank=True)
        target = ws.cell(1, len(AUTO) + 1 + names.index(name)).column_letter
        dv.add(f"{target}2:{target}{max(len(rows) + 1, 2) + 500}")
        ws.add_data_validation(dv)
    widths = {"case_id": 14, "Когда (Москва)": 16, "Кто": 12, "Чат": 12, "Вход": 14, "Что пришло": 60, "Аудио": 26,
              "Инструменты": 60, "Ответ ассистента": 60, "Модель": 14}
    for i, name in enumerate(AUTO + names, start=1):
        cell = ws.cell(1, i)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", start_color="FFF2CC" if name in names else "D9E1F2")
        ws.column_dimensions[cell.column_letter].width = widths.get(name, 24)
    for line in ws.iter_rows(min_row=2):
        for cell in line:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "F2"
    wb.save(out)
    return len(rows), len(old)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--snapshot", required=True, type=Path, help="the unpacked data/ folder of a snapshot")
    ap.add_argument("--out", required=True, type=Path, help="the table to write (.xlsx)")
    ap.add_argument("--owner", default="", help="the owner's Telegram ID")
    ap.add_argument("--operator", default="", help="the operator's Telegram ID")
    a = ap.parse_args()
    who = {k: v for k, v in ((a.owner, "владелец"), (a.operator, "оператор")) if k}
    total, kept = write(cases(a.snapshot, who), a.out)
    print(f"{total} rows written to {a.out}; labels carried over for {kept} of them")


if __name__ == "__main__":
    main()
