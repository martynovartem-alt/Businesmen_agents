# Legal support

**Status: step 0 only.** The skill is not built yet. This page covers the checks that are run on
the VM first, because their results can change the design. The design itself (the BRD) is kept
outside the repo.

Legal support will be a tool server of its own, `legal`, next to tasks, reports and creative. It
holds only the model key and the settings. In step 0 it has three operator check tools and
nothing else.

## Step 0: what is checked and why

| # | Question | How | What it decides |
| --- | --- | --- | --- |
| 1 | Which legal sites give their text to a program from the VM | `legal-probe sources` | Whether ConsultantPlus and Garant stay on the allow-list. If neither can be read, the build stops |
| 2 | Does the writer model take web search limited to the list together with a tool of ours | `legal-probe search` | Whether search runs inside the model request or as our own code |
| 3 | Does the writer model read a photographed page | `legal-probe page` | Whether phone photos can be an input |
| 4 | Does a Word file reach the chat | `legal_probe_file` in Telegram | How the result is delivered |
| 5 | Can the tool read a file the owner sent | `legal_probe_incoming` in Telegram | How documents get into the skill |
| 6 | How long may one tool call run | `legal_probe_wait` in Telegram | One long call, or start now and deliver later |

## Install on a running VM

```bash
# get the code and rebuild the image
vm$ cd ~/Businesmen_agents/ai-secretary && git pull && docker compose build
# open the live Hermes config (it was installed once and is not replaced by a rebuild)
vm$ nano data/hermes/config.yaml
```

1. Under `platform_toolsets:`, add `mcp-legal` to the `telegram:` list:

```yaml
platform_toolsets:
  telegram: [mcp-tasks, mcp-booking_reports, mcp-creative, mcp-legal, memory, skills, cronjob]
```

2. Under `mcp_servers:`, after the `creative:` block and with the same indent, add:

```yaml
  legal:
    command: /usr/local/bin/secretary-legal-mcp
    env:
      SECRETARY_CONFIG: "${SECRETARY_CONFIG}"
      OPENROUTER_API_KEY: "${OPENROUTER_API_KEY}"
      HERMES_HOME: "${HERMES_HOME}"
    timeout: 1200                   # seconds one tool call may run; a legal document can take ten minutes and more
```

3. At the end of the file, at the left margin, add the lines that put the "still working" note
   into Russian. Without them the owner sees a technical line in English every three minutes:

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
# start the container with the new image and the new config
vm$ docker compose up -d
# watch the start-up; stop watching with Ctrl+C once the gateway is running
vm$ docker compose logs -f --since 1m
```

## Checks 1 to 3: commands on the VM

```bash
# check 1: open one test page on every legal site and print what came back (free)
vm$ docker compose exec secretary secretary-ops legal-probe sources
# check 2: one request to the writer model with search and a tool of ours together (a few cents)
vm$ docker compose exec secretary secretary-ops legal-probe search
# check 2 again with the Exa search engine in place of the model's own search (a few cents)
vm$ docker compose exec secretary secretary-ops legal-probe search --engine exa
```

Check 3 needs a phone photo of one printed page. Use a page with no passport numbers and no bank
details: a photo goes to the model provider as a picture and cannot be masked.

```bash
# make the folder for test files (it is under data/, which git ignores)
vm$ mkdir -p ~/Businesmen_agents/ai-secretary/data/local/legal/probe
# copy the photo from the Mac into the VM (run this one on the Mac)
mac$ multipass transfer ~/Desktop/page.jpg secretary:Businesmen_agents/ai-secretary/data/local/legal/probe/page.jpg
# check 3: the writer model copies out the text of the page; each --expect is a word that is on the page
vm$ docker compose exec secretary secretary-ops legal-probe page --file /data/local/legal/probe/page.jpg --expect "арендатор"
```

The same command takes a scanned PDF in place of the photo.

To test one more site or page:

```bash
# open any page and say which words must be on it
vm$ docker compose exec secretary secretary-ops legal-probe sources --url "https://www.consultant.ru/document/cons_doc_LAW_5142/" --expect "Гражданский кодекс"
```

## Checks 4 to 6: messages to the bot

Send these to the bot in Telegram, from the operator's account, one at a time.

1. **File delivery.** «Вызови инструмент legal_probe_file и сделай, как сказано в его ответе.»
   Pass: a Word file `proverka.docx` arrives and opens. If only text arrives, send
   «Вызови legal_probe_file со style="path" и сделай, как сказано в его ответе.» and note which of
   the two worked.
2. **Incoming file.** Send the bot any PDF with the caption «Вызови legal_probe_incoming с путём к
   этому файлу и покажи ответ как есть.» Pass: the answer has `ok: true` and `kind: pdf`. Repeat
   with a Word file, then with a photo.
3. **Long call.** «Вызови legal_probe_wait с seconds=420 и покажи его ответ.» Pass: about seven
   minutes later the bot writes «Инструмент ждал 420 секунд и вернул ответ.» Note every other
   message the bot sends while it waits.

The bot's own logs show what it received and why a file was or was not sent:

```bash
# the last lines about files and tools after a test message
vm$ docker compose logs --since 15m | grep -iE "media|document|legal|timeout" | tail -40
```

## What the Hermes source says (v2026.9.24)

Read from the source at the pinned tag on 4 December 2026. These are expectations; the checks
above confirm them on the real install.

- **File delivery.** Telegram replies are streamed by default. In a streamed reply only an
  explicit line `MEDIA:/absolute/path` becomes an attachment; a bare path is left as text
  (`gateway/run_notifications.py`). `.docx` is on the list of file types that are sent.
- **Incoming files.** A PDF or Word file is saved under `/opt/data/cache/documents/` and the
  assistant gets a note with the path, not the text (`gateway/run.py`). A photo, also one sent as
  a file, goes to the assistant's own model as a picture (`agent/image_routing.py`).
- **Long calls.** A tool call is cut off after the `timeout` of its server, 300 seconds unless
  set. While a tool runs, a heartbeat keeps the turn alive (`agent/tool_executor.py`), and the
  bot sends a "still working" note every 180 seconds (`agent.gateway_notify_interval`).

## Settings

In `data/local/client.yaml`; a change takes effect after `docker compose restart`.

```yaml
legal:
  writer_model: anthropic/claude-fable-5.2   # the model that researches and writes
  extra_sites: []                            # sites allowed on top of the built-in list
```

## After step 0

The three `legal_probe_*` tools are removed from the server when the real legal tools are added.
The `secretary-ops legal-probe` commands stay, for the day a site changes or the model is replaced.
