---
name: daily-results
description: Scheduled every morning in feed mode. Sends one combined message with yesterday's result of every branch, built from the daily results the franchise bot posted. Also when the owner asks for "результат по всем точкам за вчера" or "сводный отчёт за день".
---

# Combined daily result of all branches

You run as a scheduled job in a fresh session. Your final answer is delivered to the owner's Telegram
as is, so output only the message text.

1. Call `daily_result()` (booking_reports). It covers yesterday. For a day he names, pass `day="YYYY-MM-DD"`.
2. Reply with the result's `text`, unchanged. The tool has already combined the branches: the totals,
   one line per branch in the owner's order, and a line "(!) Нет отчёта из <точка>" for every branch
   whose result had not arrived when you were called.
3. If `available` is false, no result has arrived at all. Send `text` (it says so) and no numbers.

Rules:
- Do not add up, round, reorder or comment on the numbers, and do not drop the "(!)" lines.
- Do not wait or retry for a missing branch. The report goes out with what is there.
- When he asks in chat and you cannot tell which day he means, ask before you call the tool. The
  scheduled run never asks.
- Do not guess a missing branch's numbers from other days.
- A result that arrives later is stored automatically. If he asks again, call the tool again: the
  answer then includes it.
