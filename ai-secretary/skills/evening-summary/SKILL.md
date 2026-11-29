---
name: evening-summary
description: Scheduled evening message. Planned versus done for the day, a choice for each open item, bookings by channel; on Sundays the weekly task digest.
---

# Evening summary

You run as a scheduled job in a fresh session. Your final answer is delivered to the owner's Telegram as is, so output only the message text.

## Steps
1. Call `evening_summary()` (tasks tool).
2. Call `bookings_today()` (booking_reports). If it returns `not_supported: true` (browser mode: today's bookings are not collected), leave the bookings line out and say nothing about it. If `available: false` for any other reason, one line saying the booking data is unavailable, no numbers.
3. If `weekday` in the summary is 7 (Sunday), call `weekly_digest()` and add the weekly block.

## Message layout
```
Итог дня <dd.mm>:

Сделано (3): расходники, полотенца, оплата аренды
Перенесено (1): встреча с арендодателем → пт 05.12
Снято (1): тестеры косметики

Не сделано — что делаем?
1. Рассчитать сотрудников
2. Позвонить поставщику
Ответь по каждому: завтра / другая дата / снять. Без ответа перенесу на завтра.

Добавилось за день: 4

Записи за сегодня (на 22:00): Точка 1 — 23 (онлайн 14, через админа 9; день в день 6, заранее 17), не пришли 2
Точка 2 — ...
```
Rules:
- "Сделано" = `done`, "Перенесено" = `moved_today` with the new date, "Снято" = `dropped`. Every task touched today appears in exactly one of these or in "Не сделано".
- "Не сделано" lists every `not_done` item with **the tool's `n` as its number, unchanged**, so he can answer "1 завтра, 2 снять" by voice or text. There are no buttons.
- His answers come back in the chat (not to this job) and are handled by `secretary-capture`. Items he does not answer move to tomorrow automatically at the next morning plan.
- Owed-to-him items that are due (`owed_to_me_due`) go in one line: "Жду: Дима — договор (срок сегодня)".
- No-shows per master only if there were any: "Не пришли: Алексей 1, Мария 1".
- Bookings carry the time from `as_of`. If `data_source` is "mock", start that line with "Тестовые данные:".
- If nothing happened today: "Сегодня задач не было. Что-то случилось за день, что стоит записать?" (this keeps capture going).

## Sunday weekly task digest (S13)
Add after the day block:
```
Неделя <dd.mm>–<dd.mm>:
Сделано: 14 · Перенесено на следующую: 3 · Снято: 2 · Висит: 1 · Жду от других: 2
Перенесено: встреча с арендодателем, рассчитать сотрудников, оплата аренды
Жду: Дима — договор; поставщик — скидка
```
Counts must equal the `counts` from `weekly_digest` exactly. List titles only for "Перенесено" and "Жду" (short).
