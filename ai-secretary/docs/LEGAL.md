# Legal support

**Status: build step 1, legal answers.** The owner asks a legal question in Telegram and gets an
answer that was checked against its sources. Contracts, claims and documents as input come in the
next steps. The design (the BRD) is kept outside the repo.

Legal support is a tool server of its own, `legal`, next to tasks, reports and creative. It holds
only the model key and the settings and cannot read tasks or reports.

## What the owner sees

1. He asks in his own words, by text or voice.
2. If a fact decides the answer (who the parties are, what the contract says, dates, amounts), the
   bot asks up to five short questions. «Не знаю» is an answer.
3. The bot writes «Принял. Понял задачу так: …» with the question as the tool understood it, and
   that the answer takes 3–6 minutes. The work is already running at that moment.
4. The answer arrives. If it is not ready after five and a half minutes, the bot says so and the
   answer is delivered by a one-off scheduled check a few minutes later.
5. The writer may stop in the middle and ask one more question, when the answer turns on a fact
   nobody asked about. Questions are sent at most twice per request; after that the work goes on
   and names what it had to assume.

The answer has fixed parts, built by code:

| Part | What it holds |
| --- | --- |
| The conclusion | The first paragraph: two or three sentences |
| «Исходил из того, что» | Facts the writer assumed because nobody stated them |
| The reasons | Why, and what to do. Each statement of law carries a mark `[1]` |
| «Источники» | For each mark: the norm, the edition date of the page, the day it was read, the link. A page with no edition date says so. An act cited only as repealed is marked «утратил силу» |
| «Не удалось проверить» | Norms whose source failed the check (the sentences that rested on them are cut from the text), numbers the writer counted by itself, norms that could not be opened |
| «Спорные места» | Each objection of the examiner that the writer did not accept, with both sides |
| «Проверь сам» | Which paper to take out and what to look for in it. A deadline that cannot be missed comes first |
| Last line | «Здесь стоит заплатить юристу: …» when 300 000 ₽ or more is at stake, or when a disputed point is left |

It is a checked draft, not a lawyer's opinion. Nobody with a licence reads it.

## How an answer is made

| Step | Who | What happens |
| --- | --- | --- |
| Intake | Writer model | Decides whether the facts are enough. Asks, refuses, or passes. It refuses a way round the law (hidden facts, sham or backdated papers, a scheme only to avoid a tax, a debt or a court decision, a disguised licensed activity) and what is out of scope (criminal defence, foreign law, tax returns, bookkeeping). It cannot answer at this step: it has no search tool. When it passes, it writes a neutral summary of the facts |
| Write | Writer model | Finds an article of the main codes and laws through the norm resolver, which gives the page of the article or says that the act has no such article. Searches only the listed legal sites for the rest. Opens pages through our tool, counts with the calculator, hands in an answer with a quote for every source |
| Code check | Code | Looks every quote up in the stored text of the page that was opened. Fails a source whose page was never opened, whose quote is not there word for word, or whose act lost force. An act cited only to say that it lost force needs no quote: the mark on its page is the proof. Traces every counted number to the task, an opened page or a calculator result. The writer gets two more tries; after that the sentences on a failed source are cut. If no checked statement of law is left, nothing is sent |
| Examine | Examiner model, another vendor | Attacks the answer as the other side's lawyer. It gets the neutral summary, not the owner's own wording, and the text of every cited page next to the statement |
| Settle | Writer model | Fixes the answer or rebuts each objection, one by one. An objection it did not answer is shown to the owner as open |
| Render | Code | Builds the message. A model never writes the list of sources |

Rules that hold in every step:

- **No answer rather than an unchecked one.** If the examiner gives no verdict, a model call fails,
  the daily limit is reached or the job runs longer than twelve minutes, the owner is told that the
  answer could not be prepared.
- **Arithmetic is done by code.** Amounts, percentages, penalties and dates go through the
  calculator tool, and the code names every number that came from nowhere.
- **The assistant never answers law itself.** `SOUL.md` and the `legal-support` skill make it pass
  every legal question to the tool and relay the tool's text word for word.
- **Nothing runs without an end.** Questions: two messages per request. Hand-ins: three per writing
  step. Model rounds: at most 36 per writing step and ten for the examiner. One round of settling. Time:
  twelve minutes per job. Money: the daily limit.

## What leaves the VM, and what is stored

- The question goes to the two models through OpenRouter, with `data_collection: deny`.
  Identifiers are swapped for tokens first: phone, e-mail, passport, SNILS, bank account, card.
  Names of people and companies are **not** masked: the owner agreed to that.
- Search requests go to the Exa search engine through OpenRouter, limited to the listed sites.
- Pages are fetched by the VM itself, only from the listed sites. A redirect to any other site is
  refused.
- On the VM, in `data/local/legal.db`: the question and the answer for `keep_days` days, fetched
  pages for seven days, and per model call the counts and the cost. The call log holds no text.

## Install on a running VM

The steps marked "step 0" are already done on a VM that ran the step 0 checks.

```bash
# get the code and rebuild the image
vm$ cd ~/Businesmen_agents/ai-secretary && git pull && docker compose build
# open the live Hermes config (it was installed once and is not replaced by a rebuild)
vm$ nano data/hermes/config.yaml
```

1. Under `platform_toolsets:`, both lists carry `mcp-legal`. The `cron:` line is new in step 1:
   the scheduled check that delivers a late answer needs the legal tools.

```yaml
platform_toolsets:
  telegram: [mcp-tasks, mcp-booking_reports, mcp-creative, mcp-legal, memory, skills, cronjob]
  cron: [mcp-tasks, mcp-booking_reports, mcp-legal, memory, skills]
```

2. (step 0) Under `mcp_servers:`, after the `creative:` block and with the same indent:

```yaml
  legal:
    command: /usr/local/bin/secretary-legal-mcp
    env:
      SECRETARY_CONFIG: "${SECRETARY_CONFIG}"
      OPENROUTER_API_KEY: "${OPENROUTER_API_KEY}"
      HERMES_HOME: "${HERMES_HOME}"
    timeout: 1200                   # seconds one tool call may run
```

3. (step 0) At the end of the file, at the left margin, the lines that put the "still working"
   note into Russian:

```yaml
display:
  long_running_notifications: generic
  status_phrases:
    mode: replace
    status:
      - "Работаю, нужно ещё несколько минут"
      - "Всё ещё работаю, результат пришлю сюда"
      - "Продолжаю, скоро вернусь с ответом"
```

```bash
# start the container with the new image and the new config; the new skill and SOUL.md are installed at start
vm$ docker compose up -d
# watch the start-up; stop watching with Ctrl+C once the gateway is running
vm$ docker compose logs -f --since 1m
# check that scheduled runs may use the legal tools: the line must contain mcp-legal
vm$ grep -n "cron: \[" data/hermes/config.yaml
```

A restart cuts a legal answer that is being prepared. The owner is told that it failed.

## First checks after the install

```bash
# free: open the cited page and look both example quotes up; EX-1 must pass, EX-2-trap must fail
vm$ docker compose exec secretary secretary-ops legal-replay --file /opt/secretary/config/legal_draft.example.json --no-examiner
# a few cents: the same two drafts, now with the examiner model attacking each one
vm$ docker compose exec secretary secretary-ops legal-replay --file /opt/secretary/config/legal_draft.example.json
```

Then ask the bot a legal question in Telegram, and read the numbers:

```bash
# one line per legal job: time, model calls, cost, cached share, pages, objections, failed sources (no text)
vm$ docker compose exec secretary secretary-ops legal-jobs
# the stored answer of one job, to compare with what the bot sent to the chat word for word
vm$ docker compose exec secretary secretary-ops legal-jobs --show L-0001
# totals per model as the model service reported them
vm$ docker compose exec secretary secretary-ops legal-spend --days 7
# what the tool server logged for the last jobs (counts only)
vm$ docker compose logs --since 30m | grep -i "legal" | tail -40
```

## Dry-run tests

A dry run tests the checks without paying for the writer: the drafts are written beforehand, and
the VM runs only the code checks and the examiner. The test sets are kept outside the repo.

A drafts file is a JSON list. Each draft has the fields the writer hands in, plus the task:

```json
{
  "id": "A-01",
  "task": "the owner's question with its facts",
  "answer": "the text with marks [1], [2]",
  "sources": [{"n": 1, "url": "page on a listed site", "norm": "п. 1 ст. 617 ГК РФ", "quote": "word-for-word quote"}],
  "assumptions": [], "unverified": [], "check_yourself": [], "stakes_rub": 0
}
```

```bash
# make the folder for test files (it is under data/, which git ignores)
vm$ mkdir -p ~/Businesmen_agents/ai-secretary/data/local/legal
# copy the drafts from the Mac into the VM (run this one on the Mac)
mac$ multipass transfer ~/Desktop/drafts.json secretary:Businesmen_agents/ai-secretary/data/local/legal/drafts.json
# free: code checks only
vm$ docker compose exec secretary secretary-ops legal-replay --file /data/local/legal/drafts.json --no-examiner
# paid, about a cent per draft: code checks and the examiner
vm$ docker compose exec secretary secretary-ops legal-replay --file /data/local/legal/drafts.json
# one draft only, and print the message the owner would get
vm$ docker compose exec secretary secretary-ops legal-replay --file /data/local/legal/drafts.json --only A-01 --show-text
```

In the output, `FAILED` is a source that did not pass, `CLOSED` means the skill would have sent
nothing, and "numbers not from the task or a page" are figures the draft worked out by itself. A
dry-run draft has no calculator, so every counted figure shows up there.

## Delivery check: a script with no model

Today the bot's own model retypes the answer into the chat. Hermes can also run a script on a
schedule with no model and send what the script prints, as it is (`hermes cron create --no-agent`;
the weekly cost line already works this way). This check shows whether a legal answer could be
delivered like that. It calls no model and costs nothing.

The test script is `scripts/legal_delivery_test.sh`. On its first run it prints a long text shaped
like a legal answer, on the second nothing, on the third a short text, on the fourth it fails on
purpose; after that it prints nothing.

Send a test to your own chat, never to the owner's. `--deliver telegram` alone means the chat in
`TELEGRAM_HOME_CHANNEL`, which is the owner's. Put your own numeric Telegram ID after the colon.
`--repeat 6` ends the job by itself after six runs.

```bash
# check that the test script was installed at container start
vm$ docker compose exec secretary ls -l /opt/data/scripts/
# start the script's run counter from zero (needed when the test was run before)
vm$ docker compose exec secretary rm -f /opt/data/scripts/.legal_delivery_test.count /opt/data/cache/.legal_delivery_test.count /tmp/.legal_delivery_test.count
# create the test job: every minute, six runs, no model; the output goes to your own chat
vm$ docker compose exec secretary hermes cron create "1m" --name "Проверка доставки" --no-agent --script legal_delivery_test.sh --deliver "telegram:YOUR_TELEGRAM_ID" --repeat 6
# after seven minutes: the jobs with their last run, status and delivery error
vm$ docker compose exec secretary hermes cron list --all
# what the gateway logged about the job
vm$ docker compose logs --since 15m | grep -iE "cron|deliver|script" | tail -40
# remove the test job if it is still listed (put its id in place of JOB_ID)
vm$ docker compose exec secretary hermes cron remove JOB_ID
```

What to look at in Telegram:

| Minute | Expected | What it shows |
| --- | --- | --- |
| 1 | The long text, probably in two messages | Whether the text arrives unchanged: underscores in the links, the marks `[1]`, the line with special signs, the last line «КОНЕЦ ПРОВЕРОЧНОГО ТЕКСТА». Whether Hermes adds a header «Cronjob Response» and a footer in English |
| 2 | Nothing | Empty output is not sent |
| 3 | A short message | Whether a script can reach the legal tool |
| 4 | A warning about a failed script | What the owner would see if the delivery script broke |
| 5 and later | Nothing | |

Then ask the bot «Что было в длинном сообщении, которое пришло несколько минут назад?». Its answer
shows whether the assistant can see a message that a script delivered.

## Settings

In `data/local/client.yaml`; a change takes effect after `docker compose restart`.

```yaml
legal:
  writer_model: anthropic/claude-fable-5.2   # the model that researches and writes
  examiner_model: openai/gpt-6.2-sol         # the model that attacks the draft; keep it from another vendor
  prompt_caching: true                       # re-read the repeated start of a prompt at a tenth of the price
  daily_limit_usd: 15                        # no model call once today's legal spend reaches it; 0 = no limit
  lawyer_threshold_rub: 300000               # from this amount the answer says a lawyer is worth paying
  keep_days: 90                              # how long a question and its answer stay on the VM
  max_minutes: 12                            # a job that runs longer is stopped and reported as failed
  extra_sites: []                            # sites allowed on top of the built-in list
```

The plan puts one answer at about $1.50 with prompt caching. `legal-jobs` shows the real figure.

## What the checks do not cover

- **The quote check proves the quote, not the conclusion.** That a norm says something is checked
  by code. That the norm fits the owner's case is checked only by the examiner model.
- **A statement of law with no mark at all** is not seen by the code. The examiner is told to look
  for it.
- **The bot retypes the answer.** The tool hands the text to the assistant, and the instruction is
  to send it unchanged. Code does not enforce this. `legal-jobs --show` prints the stored text for
  a comparison.
- **Garant pages carry no edition date and no "lost force" mark.** The writer is told to prefer
  ConsultantPlus. A Garant source says «редакция на странице не указана».
- **The official portals cannot be read from the VM** (pravo.gov.ru, the courts' own sites time
  out). The answer rests on ConsultantPlus, Garant and sudact.ru.
- **A photo or a scan is not masked.** Masking covers text. Documents as input are not built yet.
- **A name typed into a question is not masked.** That includes a customer's name. Write «клиент»
  in place of the name.
- **Scheduled runs can see the legal tools**, because the late-delivery check is one of them.
- **A late answer is delivered once.** If the owner asked «готово?» and got the answer, the
  scheduled check stays silent. If the bot was interrupted in the very moment it was sending the
  answer, he has to ask «готово?» again.

## Step 0: what was checked on the VM

Run on 4 December 2026, before the build. The commands stay, for the day a site changes or a
model is replaced.

| # | Question | Result |
| --- | --- | --- |
| 1 | Which legal sites give their text to a program from the VM | ConsultantPlus, Garant and sudact.ru do. pravo.gov.ru and the courts' sites time out |
| 2 | Does the writer model take web search limited to the list together with a tool of ours | Yes, with the Exa engine named explicitly |
| 3 | Does the writer model read a photographed page | Yes. How exactly it reads small print is measured when documents are built |
| 4 | Does a Word file reach the chat | Yes, with a line `MEDIA:/absolute/path` in the reply |
| 5 | Can the tool read a file the owner sent | Yes, from `/opt/data/cache/documents/` |
| 6 | How long may one tool call run | 420 seconds. So a job runs in the background and is picked up later |

```bash
# open one test page on every legal site and print what came back (free)
vm$ docker compose exec secretary secretary-ops legal-probe sources
# one request to the writer model with search and a tool of ours together (a few cents)
vm$ docker compose exec secretary secretary-ops legal-probe search --engine exa
# the writer model copies out the text of a photographed page; each --expect is a word that is on the page
vm$ docker compose exec secretary secretary-ops legal-probe page --file /data/local/legal/probe/page.jpg --expect "арендатор"
# open any page and say which words must be on it
vm$ docker compose exec secretary secretary-ops legal-probe sources --url "https://www.consultant.ru/document/cons_doc_LAW_5142/" --expect "Гражданский кодекс"
```

## What the Hermes source says (v2026.9.24)

Read from the source at the pinned tag and confirmed on the VM where marked.

- **File delivery** (confirmed). Telegram replies are streamed by default. In a streamed reply only
  an explicit line `MEDIA:/absolute/path` becomes an attachment (`gateway/run_notifications.py`).
- **Incoming files** (confirmed). A PDF or Word file is saved under `/opt/data/cache/documents/`
  and the assistant gets a note with the path, not the text (`gateway/run.py`). A photo, also one
  sent as a file, goes to the assistant's own model as a picture (`agent/image_routing.py`).
- **Long calls** (confirmed). Two limits apply: the tool server's own `timeout`, and a general
  limit of 420 seconds for any tool call (`agent/tool_executor.py`; the setting is
  `timeouts.tools.sequential_call`). While a tool runs, the bot sends a status line every
  180 seconds (`agent.gateway_notify_interval`).
- **A new message during a job** (confirmed). By default it interrupts the running call
  (`display.busy_input_mode: interrupt`). A legal job therefore never depends on one call.
- **Scheduled checks** (from the source only). The tool is `cronjob_manage`; the schedule `in 4m`
  means once, four minutes from now (`cron/jobs.py`). A scheduled run cannot create further jobs
  (`cron.allow_agent_scheduling: false`), and its reply `[SILENT]` sends nothing
  (`cron/scheduler_prompt.py`). With `attach_to_session: true` the delivered text is also written
  into the chat's own history, so the assistant sees it (`cron/scheduler_delivery.py`).
