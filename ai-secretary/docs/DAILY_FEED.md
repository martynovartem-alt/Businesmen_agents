# Daily results from the franchise's bot (feed mode)

Some franchises run their own bot on top of YCLIENTS that posts a daily result to Telegram:

```
<branch name>
Результат работы за 01.02.2026:

Общий доход: 20 000 ₽
...
Всего записей: 10
```

The assistant can store that message and use it. This needs no YCLIENTS API access and no
browser. It is the simplest of the three ways to get booking numbers, and the least detailed.

| | `live` (API) | `browser` (collector) | `feed` (this page) |
|---|---|---|---|
| Combined result of all branches for yesterday, every morning | no | no | **yes** |
| Weekly summary | yes, per master | yes, per location | **yes, per branch with network totals, added up from the days** |
| Monthly report | yes, per master | yes, per master | **per branch with network totals; no per-master split** |
| Today's load, today's bookings | yes | no | no |
| Income | no | no | **yes** |
| What you must run yourself | nothing | a collector on a Mac | nothing |

## How the message is read

The assistant passes the whole message to the `save_daily_report` tool. The tool reads it by
fixed rules: a known label, a colon, a number. Nothing else in the message is kept, so text in it
cannot become an instruction or a stored note. A message is refused as a whole when the branch is
not on the list in `client.yaml`, a required line is missing, a value is not a number, or the date
is in the future. Sending the same day again replaces the stored figures.

**Money.** This message carries income, and the assistant stores and shows it. That is wider
than the rest of the assistant, where money totals are refused. Turn this mode on only after the
owner has agreed to it, and write that agreement down where you keep the client's decisions.

**Client text.** The same bots can also send reviews, complaints and copies of client chats.
Do not route those to a chat the assistant reads: they are written by strangers, they carry
client names, and the assistant is told to ignore them anyway.

## Getting the message to the assistant

**A. Forward it (works today).** The owner, or you, forwards or pastes the bot's message to the
assistant. It answers "Записал результат: <точка>, <дата>."

**B. Let the assistant read the bot's group (not verified with Hermes yet).** Telegram lets one
bot read another bot's group messages only when all of this holds for the *reading* bot:

1. Bot-to-Bot Communication Mode is on (in @BotFather, in the bot's settings).
2. Group Privacy Mode is off (same place).
3. The bot is an administrator of the group.

Use a separate group for this: the owner or operator, the assistant, and the franchise bot. In the
franchise bot's cabinet bind that group and tick only the daily result. Then check whether the
message reaches the assistant:

```bash
# after the bot has posted, look at what the assistant received
vm$ cd ~/Businesmen_agents/ai-secretary && docker compose logs --since 15m secretary | tail -40
```

Hermes has two gates of its own after Telegram's. Both are closed by default, and both are set in `.env`:

```bash
# let every member of this one group talk to the assistant, the franchise bot included
# (the group ID is the negative number the franchise bot's cabinet shows after binding)
TELEGRAM_GROUP_ALLOWED_CHATS=<group id>
# admit messages written by other bots (values: mentions, all)
TELEGRAM_ALLOW_BOTS=all
```

Then `docker compose up -d`. If you changed Group Privacy in @BotFather after the assistant joined
the group, remove it from the group and add it again: Telegram remembers the old setting until then.

Keep that group to the operator, the owner and the two bots. With `TELEGRAM_GROUP_ALLOWED_CHATS`,
anyone in the group can give the assistant instructions.

These two settings come from the current Hermes documentation and have not been tried on the pinned
version (v2026.9.24). If the log shows nothing after a post by the franchise bot, the pinned version
may not have `TELEGRAM_ALLOW_BOTS`; use way A until Hermes is upgraded. A bot cannot read messages
posted before it was allowed in, so forward any results that are already in the group.

## Turn it on (VM)

```bash
# go to the project folder
vm$ cd ~/Businesmen_agents/ai-secretary
# add the branch: the first line of the bot's message, copied exactly, and the name to show
#   yclients:
#     feed_branches:
#       "<first line of branch 1's message>": "<short name for the owner>"
#       "<first line of branch 2's message>": "<short name for the owner>"
vm$ nano data/local/client.yaml
# set YCLIENTS_MODE=feed
vm$ nano .env
# recreate the container so it reads the new settings
vm$ docker compose up -d
# create the 08:50 combined report (the script adds it only in feed mode; existing jobs are skipped)
vm$ docker compose exec secretary bash /opt/secretary/scripts/create_cron.sh
```

List every branch. The order in `feed_branches` is the order in every report, and a branch on the
list with no result is what produces the "(!) Нет отчёта из ..." line. Matching the first line
ignores letter case and Latin letters that look like Cyrillic ones.

Then forward one daily result to the assistant and ask «как вчера отработали?».

Storing works in every mode, so results can be collected before the switch. The mode decides what
the scheduled messages use: in `feed` mode the Monday block and the monthly report are built from the
stored days, the 08:50 combined report is scheduled, and today's load and today's bookings are left out.

## What the owner sees

- **Every morning at 08:50 (Moscow time):** one combined message for yesterday, built from whatever
  has arrived by then:

  ```
  Результат за 01.02.2026 · точек: 3 из 4

  Итого по тем, что пришли: доход 60 000 ₽ · записей 30 (завершено 24, отменено 3) · клиентов 24, новых 6
  Средний чек 2 500 ₽ · заполненность в среднем по точкам 70.2%

  Альфа: доход 20 000 ₽ · чек 2 500 ₽ · заполненность 80.5% · записей 10 (завершено 8) · новых 2
  Бета: ...
  Гамма: ...

  (!) Нет отчёта из Дельта
  ```

  A result that arrives after 08:50 is stored; the next request for that day includes it.
- **Monday morning:** the weekly summary, same layout, with changes against the week before.
- **On the 1st:** the month, same layout, per branch.
- **On request:** «как вчера отработали?», «результат за 27 ноября», «как прошла неделя?», «итог за октябрь».

A branch with gaps is marked "данные за N из 7 дней". A change against the period before is shown
only where both periods are complete, per branch and for the network, because a partial period
would mislead.

How the weekly and monthly figures are made: sums of the daily lines; fill rate is the mean of the
days, and for the network the mean of the branches; average check is income divided by completed
bookings.

**Check the bot's timing once.** The 08:50 message reports *yesterday*. If the franchise bot's
morning post carries today's date, set its posting time to late evening so that the day it reports
is complete, and leave 08:50 as it is.

## In the Google Sheet

By default the rows go to the assistant's own sheet. To put them into another sheet, for example
one that already holds the branch's reports, share that sheet with the service-account email as
Editor and set `reports_sheet_id: "<sheet ID>"` at the top level of `data/local/client.yaml`, then
`docker compose restart`. Only the one tab is created there; nothing else in that sheet is read
or changed. Days stored before the change are copied to the new sheet at the next call.

Every stored day is appended to the tab «Точки по дням», one row per branch and day: date, branch,
income and its three parts, average check, fill rate, bookings, completed, cancelled, clients,
repeat, new, booked that day. The tab is created on the first write. A row is written once; if the
bot sends a corrected result for the same day, the assistant uses the new figures and the sheet
keeps the first row. If Google is unreachable, the rows are written at the next call.

## Limits

- No figures per master. The monthly report is per branch.
- A day whose message never arrived is simply missing; nothing is estimated.
- The scheduled job is still named «Отчёт по мастерам за месяц»; in this mode it sends the per-branch month.
- If the bot changes its wording, new lines are ignored and counted (`unknown_lines` in the tool
  result); a changed required line makes the message fail until `feed.py` is updated.
