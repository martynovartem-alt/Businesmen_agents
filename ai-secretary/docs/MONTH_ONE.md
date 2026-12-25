# Changes after the first month of real use

The owner used the assistant for a month. His requests were collected and labelled (see
[BENCHMARK.md](BENCHMARK.md); the labelled table itself is private and is not in this repository).
This page lists what was changed because of it, how to install the change and how to check it.

## What was wrong and what was done

| What happened in the month | What was changed |
|---|---|
| «Сегодня» and «завтра» landed on the wrong date, twice just after midnight. The model worked the date out from its own idea of today | The task tools take the day in words («завтра», «пятница», «+3», «23.12») and resolve it against the server clock (`tasks/dates.py`). Every saved task comes back with a `when` text («завтра, вс 06.12») and the skill confirms with that text only |
| Every scheduled message came inside an English frame: «Cronjob Response: … To stop or manage this job…» | `cron.wrap_response: false` in `config.yaml` |
| Nineteen requests to invent something were all answered by the everyday model. None reached the stronger writing model | The `creative-session` skill now lists his real words («придумай», «сценарий», «накидай идей», «как назвать») and says the assistant does not write ideas itself. `SOUL.md` has the same rule |
| Counting was done by the model in its head | Tool `calculate`: the assistant breaks the question into lines, code counts each line (`legal/calc.py`, `evaluate`), the owner gets the lines with results. Numbers, + − × /, brackets and percent only |
| The outcome of a talk was saved as a task and then sat in the plan | A fact about a person, a company or a matter goes into its card ([CARDS.md](CARDS.md)). A fact that belongs to nobody goes to `save_note`. Neither shows in a plan |
| He asked once for a task that comes back every month | Tools `add_repeat`, `list_repeats`, `stop_repeat`: monthly by day of the month, or weekly by weekday. The tool creates ordinary tasks five weeks ahead |
| A pasted list of dated events got a comment and was not saved | The capture skill: every dated line is a task on its date |
| A pasted post with «перепиши» was saved as a task | The capture skill sends it to `write-message` |
| A post took up to five tries. Messages to partners and staff were his second most frequent request | New skill `write-message` with tools `write_text`, `style_remember`, `style_show` (below) |
| A task such as «напомнить Лене про график» left him to write the message himself | The assistant sends a ready draft for that person as a message of its own, with nothing else in it, so he can copy and forward it. It never sends anything itself |

Not done, by decision: pictures, web lookup and flight tracking. Three requests in the month.

## Texts in his voice

```
owner ── Telegram ── assistant (asks if needed, passes his words on, records his corrections)
                         │  write_text(kind, material, wishes, to)
                         ▼
                 tool server "creative" ── OpenRouter ── writing model
                         │
                    creative.db, table `style`: his remarks as rules, texts he accepted as examples
```

- `write_text(kind="message" | "rewrite", …)` sends the writing model his words, the newest 30 rules
  and the newest 6 accepted texts. The model is the one set in `creative.model`; each call counts
  toward `creative.daily_limit`.
- When he corrects a draft, the assistant calls the tool again with the remark and saves the remark
  as a rule if it is about his texts in general. When he accepts a text, the text is saved as an example.
- The rules and examples stay in `creative.db` in the data folder of this installation. They are sent
  to the model provider with each request, like the rest of his text.
- Fails closed: with no key, an error or an empty answer there is no text, and the assistant says so
  in one sentence instead of writing its own.

What is stored can be read on the server:

```bash
# show the rules and accepted texts learnt so far
docker compose exec secretary python3 -c "import sqlite3; [print(r) for r in sqlite3.connect('/data/local/data/creative.db').execute('select seq, kind, text from style order by seq')]"
# remove one entry by its number (here 7), when a rule was learnt by mistake
docker compose exec secretary python3 -c "import sqlite3; c = sqlite3.connect('/data/local/data/creative.db'); c.execute('delete from style where seq = 7'); c.commit()"
```

`/data/local/data` is `data_dir` from `client.yaml`; on the VM the same folder is `data/local/data`.

## Install on a running server

```bash
# get the change
cd ~/Businesmen_agents && git pull
# rebuild the image and restart (a running legal answer is cut by a restart: check `secretary-ops legal-jobs` first)
cd ai-secretary && docker compose up -d --build
# config.yaml is copied only on the first start, so add the wrapper setting to the live file by hand
grep -q wrap_response data/hermes/config.yaml || sed -i 's/^cron:$/cron:\n  wrap_response: false/' data/hermes/config.yaml
# confirm the line is there, directly under "cron:"
grep -n -A2 '^cron:' data/hermes/config.yaml
# restart once more so the setting is read
docker compose restart
# confirm the new skill is installed
docker compose exec secretary ls /opt/data/skills | grep write-message
```

## Check it (in your own chat with the bot, not the owner's)

| Send | Expect |
|---|---|
| «завтра в 11 встреча с арендодателем» | A confirmation with tomorrow's real date and weekday |
| The same after 00:05 at night | Tomorrow counted from the new day |
| «14 июня фестиваль, 15-го мастер-класс, 21-го съёмка» | Three tasks, each on its date |
| «запомни: код от склада 4512» | «Записал заметку…»; «что у меня на сегодня» does not show it; «какой код от склада?» finds it. A fact about a person goes to a card instead: see the checks in CARDS.md |
| «каждый месяц 5-го платить аренду» | One confirmation with the next date; «что на 5-е?» shows the task |
| «посчитай: 6 мастеров, 9 клиентов в день, чек 1500, загрузка 60%, мне 30%» | Lines with results counted by the tool; one question first if something can be read two ways |
| «придумай акцию на февраль» | Questions first, then six ideas from the writing model (`secretary-ops creative-spend` grows by one) |
| «напиши Лене, чтобы прислала график на январь до пятницы» | Two messages: the confirmation first, then the text for Лена alone in its own message, ready to copy and forward |
| «короче и без пожалуйста», then «отлично» | A new draft; one rule and one example in the `style` table |
| Wait for the next scheduled message | No English header or footer around it |

## Known limits

- Notes and repeats live in the local database (`tasks.db`), which the backup script already covers.
  They are not copied to the Google sheet.
- «На следующей неделе» and «в конце месяца» are not resolved by code: the assistant asks which day.
- A weekday always means the next such day: «во вторник», said on a Tuesday, is a week from now.
- The tone is learnt from what he corrects and accepts in the chat. Texts he sends elsewhere are not seen.
- Whether the assistant follows the new skills every time can only be judged on real chats: run the
  benchmark again in two to four weeks and compare the same goals.
