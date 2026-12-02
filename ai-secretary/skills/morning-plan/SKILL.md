---
name: morning-plan
description: Scheduled morning message. Builds today's plan; on Mondays adds the weekly booking digest.
---

# Morning plan

You run as a scheduled job in a fresh session. Your final answer is delivered to the owner's Telegram as is, so output only the message text.

## Steps
1. Call `morning_plan()` (tasks tool). It already moved undecided items from earlier days to today, and it gives every item its list number `n`.
2. Call `today_load()` (booking_reports). If it returns `not_supported: true` (browser mode: today's load is not collected), leave the load line out and say nothing about it. If it returns `available: false` for any other reason, write one line "Загрузка: данные сейчас недоступны." and no numbers.
3. If `weekday` in the plan is 1 (Monday), also call `weekly_report()` and add the weekly block (below).

## Message layout (Russian, one phone screen where possible)
```
Доброе утро. План на <день недели> <dd.mm>:

1. 11:00 встреча с арендодателем
2. Заказать расходники
3. ...

Перенесено с прошлых дней:
4. Рассчитать сотрудников (переносов: 2)

Жду от других:
5. Дима — договор (срок был вчера)
6. Поставщик — скидка (без срока)

Загрузка на 09:00: Точка 1 — 72%, Точка 2 — 64%
```
Rules:
- Order: `today`, then `carried_over`, then `owed_to_me`, then the load block (S10).
- **Use the tool's `n` as the list number for every item, unchanged.** When he answers "2 сделал", the chat looks the number up in the list the tool recorded; a renumbered list would point at the wrong task.
- Omit empty sections. If there are no tasks at all: "На сегодня задач нет. Пиши или надиктуй, что запланировано."
- Show the move count only when it is 2 or more.
- In `owed_to_me`, an item with `due_date` null has no deadline: write "(без срока)" and never "срок был".
- Load per location in one line, with the time from `as_of`; add per-master load only if he asked for it (check memory).
- If `data_source` is "mock", start the load line with "Тестовые данные:".
- Do not invent tasks, meetings or numbers. Use only tool output.
- If `sheet_status` is "unreachable", do not mention it; the operator is alerted separately.

## Monday weekly booking block (Y7)
After the load line:
```
Неделя <dd.mm>–<dd.mm> к прошлой:
Точка 1: заполняемость 71% (+2), визитов 182 (+12), новых 21 (−3), не пришли 6 (+1), записей онлайн 95 / через админа 70
Точка 2: ...
Заполняемость по мастерам: Алексей 74% (+3), Мария 68% (−2), ...
```
Signs show the change against `previous_week`. If the report is unavailable, one line saying so and no numbers.

**If the result has `text`** (browser mode: YCLIENTS' own figures per location), put `text` in place of the block above, unchanged. The changes and the 🟢/🔴 marks are already worked out in it; there is no per-master line and no online/admin split in this mode. When `available` is false, `text` is the one line to send.
