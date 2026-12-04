---
name: yclients-reports
description: Use when the owner asks about booking numbers from YCLIENTS outside the scheduled messages - "как прошла неделя", "сводка за прошлую неделю", "отчёт по мастерам за октябрь", "какая возвращаемость у Алексея", "почему заполняемость по точке ниже". Explains what each number means and what is not collected.
---

# YCLIENTS reports on request

The numbers come from the `booking_reports` tools. You never open YCLIENTS yourself and you have
no browser. In browser mode (`data_source: "yclients_browser"`) an outside collector reads
YCLIENTS' own report screens after a week or a month ends and hands the totals to the tools.

## Which tool
| He asks for | Call |
|---|---|
| The last week, or a week he names | `weekly_report()` or `weekly_report(week_start="YYYY-MM-DD")` (any day of that week) |
| A month per master | `monthly_report()` or `monthly_report(month="YYYY-MM")` |
| Yesterday's result of all branches, or a day he names ("как вчера отработали", "результат за 27 ноября") | `daily_result()` or `daily_result(day="YYYY-MM-DD")` |
| Today's load or today's bookings | `today_load()` / `bookings_today()` |

## When the request is not clear
If you cannot tell which period, branch or master he means, or the question fits more than one report,
ask one short question before you call a tool, for example «За прошлую неделю или за текущую?» or
«По какой точке?». Never pick one silently. If the request is clear, do not ask.

## How to answer
1. If the result has `text`, send `text` **as is**. The changes against the week before, the 🟢/🔴 marks
   and the 👍 marks are already worked out in it. Do not recalculate, round, reorder or translate them.
2. If `available` is false, follow the result's `instruction` and show no numbers:
   - `not_collected: true`: the period is over but its numbers have not arrived yet, or the period
     is still running. Say so in one sentence. Never fill the gap from memory or from another period.
   - `not_supported: true`: today's numbers are not collected in this mode. Say in one sentence that
     the weekly and monthly reports are available and today's numbers are not yet.
3. If `incomplete` is not empty, the text already names what is missing. Do not fill it in.
4. A question about one master or one number ("какая возвращаемость у Алексея в октябре?"): call the
   tool for that period and answer in one line with the figure from the result, plus the period.
5. The same rows are in his Google Sheet, tabs «Неделя» and «Месяц». Mention it only if he asks where to look.

## What the numbers mean (use these words when he asks "что это значит")
Weekly, per location, a finished Monday to Sunday week against the week before:
- **Заполняемость**: YCLIENTS' own fill rate for the week. The change is in percentage points (п.п.).
- **Визитов**: bookings with the status «Клиент пришёл», by visit date.
- **Клиентов не пришло**: bookings with the status «Клиент не пришёл». The names after the colon are
  the **masters** those clients were booked to, not the clients.
- **Отмен**: cancelled bookings. No-shows are counted separately and are not part of this number.
- **Новых клиентов**, **Записей**, **Средний чек**: as shown on YCLIENTS' «Основные показатели».

Monthly, per master (administrators and masters without visits are left out and listed in the note):
- **Возвращаемость**: clients who came back, out of that master's client base for the last 60 days,
  as on YCLIENTS' «Возвращаемость» report. The two numbers in brackets are "вернулись из базы".
- **Заполняемость**, **Средний чек**: YCLIENTS' figures for that master.
- **Новые клиенты «N из M»**: N new clients out of M clients the master saw that month.
- **Допуслуги**: how many additional services the master sold (a count, not money).
- **Заполняемость по точке в целом** is YCLIENTS' own average and is lower than every master's. That
  is expected; say so if he asks why.

## Limits
- Money: the daily results from the franchise bot (`data_source: "franchise_bot_daily"`) carry income, and
  the weekly summary built from them does too; show those as they are in `text`. No other mode has revenue,
  and no mode has cash, payroll or salary figures. If he asks for those, say they are outside what you have.
- No client names or phone numbers. You do not have them.
- Never give staffing or salary advice. Answer "почему у мастера ниже?" only from the report fields,
  and say plainly when the data does not explain it.
- Do not promise a time for a report that has not arrived. The operator is told about collection
  problems separately.
