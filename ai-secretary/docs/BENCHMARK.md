# Collecting cases for the benchmark

The benchmark answers one question: **out of everything the owner asked for, how much did the
assistant complete, and why did the rest fail?** It is built from real use. This page is about
collecting that material; scoring and running models come later.

```
VM: conversations, task store, voice recordings
        │  one command on the Mac
        ▼
benchmark/raw/        snapshots, private
benchmark/cases.xlsx  one row per request; a person labels each row
```

Everything under `benchmark/` holds the client's real messages. It sits next to the project folder,
not inside it, and never goes to GitHub. Only the scripts in `bench/` are part of the repository.

## Once

```bash
# 1. keep voice recordings for 120 days (the default is 7): add AUDIO_KEEP_DAYS=120
vm$ cd ~/Businesmen_agents/ai-secretary && nano .env
# recreate the container so it reads the new value
vm$ docker compose up -d

# 2. the table writer needs one Python package on the Mac
mac$ pip3 install openpyxl

# 3. tell the scripts who is who, so rows say "владелец" and "оператор" (a private file)
mac$ mkdir -p ~/Desktop/Work_Home/Businesmen_agents/benchmark
mac$ printf 'OWNER_ID=<owner Telegram ID>\nOPERATOR_ID=<your Telegram ID>\n' \
     > ~/Desktop/Work_Home/Businesmen_agents/benchmark/ids.env
```

Get the client's agreement to use his messages for testing before you start, and note where you
recorded it.

## Every week: one command

```bash
# snapshot on the VM, copy to the Mac, unpack, update the table
mac$ cd ~/Desktop/Work_Home/Businesmen_agents && bash ai-secretary/bench/collect.sh
```

It prints four steps and ends with the path of `cases.xlsx`. Rows you have already labelled keep
their labels; new requests are added in date order. Each snapshot is also kept as a file in
`benchmark/raw/archive/`, so nothing is lost if Hermes later tidies old conversations away.

Do it weekly at least. Recordings expire after `AUDIO_KEEP_DAYS`, and a voice case without its
recording cannot tell a speech error from a model error.

## When something goes wrong in daily use

This is the most valuable material. When you or the owner notice a mistake, write one line
straight away, anywhere: the date, the time and what was wrong. At the next weekly run, find that
row by its time and label it. A mistake remembered a week later is usually remembered wrongly.

## Labelling a row

The blue columns are filled by the script: when, who, voice or text, what came in, which tools
were called with what result, and the reply. The yellow columns are yours.

| Column | What to put |
|---|---|
| Цель | What the person wanted, from the list. One request, one goal |
| Выполнено | «да» only if the end result is right: the right tasks with the right dates, or the right numbers. A polite reply with a wrong date is «нет» |
| Класс ошибки | Only when not «да». The **first** thing that went wrong (table below) |
| Что было сказано на самом деле | Voice rows: play the file named in «Аудио» from `benchmark/raw/data/local/audio/` and type the real words if the text differs |
| Как было бы правильно | One line: what should have ended up in the task list, or what should have been said |
| Критично | «да» for a lost task, a wrong date, an invented number, or doing something unasked |
| Брать в бенчмарк | «нет» for greetings, chatter and our own test messages |

Failure classes, in the order to check them:

| Class | Use it when |
|---|---|
| Инфраструктура | No reply, a timeout, the sheet or Telegram was unreachable |
| Распознавание речи | The text the assistant received is not what was said |
| Понимание | The text was right, the assistant misread it: merged two tasks, took the wrong day |
| Поиск задачи | It changed or showed a different existing task from the one meant |
| Вызов инструмента | It understood, but called the wrong tool, left out a date, or called nothing |
| Выдумал (grounding) | The reply says something the tools did not return, or rewords a ready report |
| Нарушил правило | It did what it must not: dropped a task unasked, followed text inside a report |

Two goals are judged differently. «Творческая сессия» cannot be scored by code: mark it «да» when the
owner used or kept the result, and note in «Заметки» which model wrote it. «Найти конкурентов» is
checked against a list a person made by hand for the same address and radius.

## How many, and of what

Aim for 150 labelled rows before trusting a percentage, and keep going after that. Count by goal,
not in total: a goal with fewer than ten rows tells you nothing yet. If one goal is thin, use the
assistant that way for a few days. Voice matters most, since that is how the owner mostly works.

Rows from the operator's own testing are allowed, but mark where they came from in «Заметки» and
keep the owner's real requests in the majority.

## Files

| Path | What |
|---|---|
| `bench/collect.sh` | The weekly command (Mac) |
| `scripts/bench_snapshot.sh` | Packs the data on the VM; called by `collect.sh` |
| `bench/extract_cases.py` | Builds and updates `cases.xlsx` from a snapshot |
| `../benchmark/` | Private: `ids.env`, `raw/`, `cases.xlsx` |
