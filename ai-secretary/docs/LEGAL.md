# Legal support

**Status: build step 1, legal answers.** The owner asks a legal question in Telegram and gets an
answer that was checked against its sources. Contracts, claims and documents as input come in the
next steps. The design (the BRD) is kept outside the repo.

Legal support is a tool server of its own, `legal`, next to tasks, reports and creative. It holds
only the model key and the settings and cannot read tasks or reports.

## What the owner sees

1. He asks in his own words, by text or voice.
2. If a fact decides the answer (who the parties are, what the contract says, dates, amounts), the
   bot asks up to three short questions. It asks at most twice; after that it goes on and lists
   what it had to assume.
3. The bot writes «Принял. Готовлю ответ с проверкой по источникам, это займёт 3–6 минут.»
4. The answer arrives. If it is not ready after five and a half minutes, the bot says so and the
   answer is delivered by a one-off scheduled check a few minutes later.

The answer has fixed parts, built by code:

| Part | What it holds |
| --- | --- |
| The answer | The conclusion first, then why. Each statement of law carries a mark `[1]` |
| «Исходил из того, что» | Facts the writer assumed because nobody stated them |
| «Источники» | For each mark: the norm, the edition date of the page, the link |
| «Не удалось проверить» | Statements whose source failed the check, and norms that could not be opened |
| «Спорные места» | Where the examiner objected and the writer did not agree |
| «Проверь сам» | Which paper to take out and what to look for in it |
| Last line | From 300 000 ₽ at stake: show this to a lawyer before acting |

It is a checked draft, not a lawyer's opinion. Nobody with a licence reads it.

## How an answer is made

| Step | Who | What happens |
| --- | --- | --- |
| Intake | Writer model | Decides whether the facts are enough. Asks, refuses (a request to get round the law), or passes. It cannot answer at this step: it has no search tool |
| Write | Writer model | Searches only the listed legal sites, opens pages through our tool, counts with the calculator, hands in an answer with a quote for every source |
| Code check | Code | Looks every quote up in the stored text of the page that was opened. Fails a source whose page was never opened, whose quote is not there word for word, or whose act lost force. The writer gets two more tries; after that the failed source is cut from the answer |
| Examine | Examiner model, another vendor | Attacks the answer: does the conclusion follow from the quote, is a norm missing, is an assumption passed off as a fact |
| Settle | Writer model | Fixes the answer or rebuts the objection. A rebuttal is shown to the owner as a disputed point |
| Render | Code | Builds the message. A model never writes the list of sources |

Rules that hold in every step:

- **No answer rather than an unchecked one.** If the examiner gives no verdict, a model call fails
  or the daily limit is reached, the owner is told that the answer could not be prepared.
- **Arithmetic is done by code.** Amounts, percentages, penalties and dates go through the
  calculator tool; the writer is told not to count.
- **The assistant never answers law itself.** `SOUL.md` and the `legal-support` skill make it pass
  every legal question to the tool and relay the tool's text word for word. Tax advice stays out
  of scope.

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
```

## First checks after the install

Run these before the first real question. The second one is the first paid call to the examiner
model with search and our tools together; step 0 tested that only for the writer.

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
# paid, a few cents per draft: code checks and the examiner
vm$ docker compose exec secretary secretary-ops legal-replay --file /data/local/legal/drafts.json
# one draft only, and print the message the owner would get
vm$ docker compose exec secretary secretary-ops legal-replay --file /data/local/legal/drafts.json --only A-01 --show-text
```

## Settings

In `data/local/client.yaml`; a change takes effect after `docker compose restart`.

```yaml
legal:
  writer_model: anthropic/claude-fable-5.2   # the model that researches and writes
  examiner_model: openai/gpt-6.2-sol         # the model that attacks the draft; keep it from another vendor
  prompt_caching: true                       # re-read the repeated start of a prompt at a tenth of the price
  daily_limit_usd: 15                        # no model call once today's legal spend reaches it; 0 = no limit
  lawyer_threshold_rub: 300000               # from this amount the answer says to show it to a lawyer
  keep_days: 30                              # how long a question and its answer stay on the VM
  extra_sites: []                            # sites allowed on top of the built-in list
```

The plan puts one answer at about $1.50 with prompt caching. `legal-jobs` shows the real figure.

## Limits to know

- **A photo or a scan is not masked.** Masking covers text. Documents as input are not built yet;
  when they are, a photographed page reaches the model as a picture, with everything on it.
- **Garant pages carry no edition date.** The writer is told to prefer ConsultantPlus, whose pages
  name the edition and say when an act lost force.
- **The official portals cannot be read from the VM** (pravo.gov.ru, the courts' own sites time
  out). The answer rests on ConsultantPlus, Garant and sudact.ru.
- **The quote check proves the quote, not the conclusion.** That a norm says something is checked
  by code. That the norm fits the owner's case is checked only by the examiner model.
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

Read from the source at the pinned tag and confirmed on the VM.

- **File delivery.** Telegram replies are streamed by default. In a streamed reply only an
  explicit line `MEDIA:/absolute/path` becomes an attachment (`gateway/run_notifications.py`).
- **Incoming files.** A PDF or Word file is saved under `/opt/data/cache/documents/` and the
  assistant gets a note with the path, not the text (`gateway/run.py`). A photo, also one sent as
  a file, goes to the assistant's own model as a picture (`agent/image_routing.py`).
- **Long calls.** Two limits apply: the tool server's own `timeout`, and a general limit of
  420 seconds for any tool call (`agent/tool_executor.py`; the setting is
  `timeouts.tools.sequential_call`). While a tool runs, the bot sends a status line every
  180 seconds (`agent.gateway_notify_interval`).
- **A new message during a job.** By default it interrupts the running call
  (`display.busy_input_mode: interrupt`). A legal job therefore never depends on one call.
- **Scheduled checks.** The tool is `cronjob_manage`; the schedule `in 4m` means once, four
  minutes from now (`cron/jobs.py`). A scheduled run cannot create further jobs
  (`cron.allow_agent_scheduling: false`), and its reply `[SILENT]` sends nothing
  (`cron/scheduler_prompt.py`).
