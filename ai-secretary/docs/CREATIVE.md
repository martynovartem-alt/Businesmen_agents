# Creative sessions

The owner says «давай придумаем сценарий фестиваля» and gets ideas, a worked-out text and a
critique. The everyday model runs the conversation. The writing is done by a second, stronger
model, Claude Opus 5.5 by default, at a higher temperature.

```
owner ── Telegram ── assistant (everyday model: asks, saves, never writes the ideas)
                         │  creative_draft(step, brief)
                         ▼
                 tool server "creative" ── OpenRouter ── writing model (no tools)
```

## What the owner sees

1. Always at least one question before the ideas, at most three: for whom and how many people, what
   is fixed, the tone. The tool refuses to write ideas until he has answered.
2. Six different ideas. He picks one, mixes two, or asks for more.
3. The chosen idea worked out in 600 to 800 words.
4. On request, a critique: what could go wrong and what is undecided.
5. «Сохранить в идеи?» puts it into the «Идеи» tab of his sheet. Tasks are made only if he says yes.

## Settings

In `data/local/client.yaml`; a change takes effect after `docker compose restart`.

```yaml
creative:
  model: anthropic/claude-opus-5.5   # any OpenRouter model ID
  temperature: {options: 1.0, develop: 0.8, critique: 0.3}
  max_tokens: 3000
  daily_limit: 40                    # calls a day; one full session is three calls
```

The key is the assistant's own `OPENROUTER_API_KEY`.

**Temperature does not apply to every model.** Checked on OpenRouter's model list on 1 December 2026:
Claude Opus 4.7 and newer, including the default Opus 5.5, do not take a temperature setting. The tool
reads that list, sends a temperature only to models that take it, and reports `temperature_applied`
in its result. On Opus 5.5 the three steps therefore differ by their instructions, not by temperature.
To see which models take it:

```bash
# print every model whose name contains the word, and whether it takes a temperature
vm$ curl -s https://openrouter.ai/api/v1/models | python3 -c "
import sys, json
for m in json.load(sys.stdin)['data']:
    if 'sonnet' in m['id'] or 'opus' in m['id']:
        print(m['id'], '| temperature:', 'temperature' in m.get('supported_parameters', []))"
```

## Cost

Estimated from text length, not measured: about 4 US cents for one worked-out text on Opus 5.5 and
about 8 cents for a whole session. `daily_limit` is the ceiling: 40 calls a day is at most a few
dollars. The real figures are on openrouter.ai/activity, filtered by the model.

## Safety

- The writing model receives the brief and nothing else. It has no tools, so it cannot read or
  change tasks, reports or memory.
- The tool server holds only the model key and the settings.
- The text comes back to the owner unchanged and is never treated as instructions.
- The brief goes to the model provider through OpenRouter, like every other message. A brief with
  plans the owner considers sensitive is the place to be careful.

## Turning it on for an install that is already running

New installs get it automatically. On a VM that has started before, the live Hermes config was
installed once and has to be told about the new tool server by hand.

```bash
# get the code and rebuild
vm$ cd ~/Businesmen_agents/ai-secretary && git pull && docker compose build
# open the live config
vm$ nano data/hermes/config.yaml
```

1. Under `platform_toolsets:`, add `mcp-creative` to the `telegram:` list:

```yaml
  telegram: [mcp-tasks, mcp-booking_reports, mcp-creative, memory, skills, cronjob]
```

2. Under `mcp_servers:`, after the `booking_reports:` block and with the same indentation, add:

```yaml
  creative:
    command: /usr/local/bin/secretary-creative-mcp
    env:
      SECRETARY_CONFIG: "${SECRETARY_CONFIG}"
      OPENROUTER_API_KEY: "${OPENROUTER_API_KEY}"
    timeout: 240
```

```bash
# restart with the new image and config
vm$ docker compose up -d
# the list must now show three servers: tasks, booking_reports, creative
vm$ docker compose exec secretary hermes mcp list
```

Then write to the bot: «Давай придумаем акцию к Новому году».

## Trying another model

Change `creative.model` to another OpenRouter ID, restart, and run the same brief. Compare the
texts without looking at the model names. The first comparison (one brief, one run each of Opus,
Sonnet and Haiku) is linked from the BRD.
