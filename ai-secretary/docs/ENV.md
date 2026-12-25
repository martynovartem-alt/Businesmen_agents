# Environment reference

Every setting the assistant reads from its environment, what it is and where to get it. All of them live in one file, `.env`, next to `docker-compose.yml`. Start from `.env.EXAMPLE`:

```bash
# create your .env from the example and make it readable only by you
cp .env.EXAMPLE .env && chmod 600 .env
```

`.env` is never committed; git ignores it. Each client gets his own `.env` with his own values.

## Secrets

Anyone holding these can act as the assistant. Keep them only in `.env` and `secrets/` on the server.

| Variable | What it is | Where to get it | If it leaks |
|---|---|---|---|
| `OPENROUTER_API_KEY` | Key for the models, through OpenRouter: the assistant's own model, and the stronger models of creative sessions and legal support. Starts with `sk-or-`. Make one per client and set a credit limit on it | openrouter.ai/keys → Create key | Delete the key there and create a new one |
| `YANDEX_MAPS_API_KEY` | Optional. Key of Yandex "API Поиска по организациям": the list of competitors around a branch. Free up to 500 requests a day | developer.tech.yandex.ru → Подключить API | Delete the key in the cabinet and create a new one |
| `DGIS_API_KEY` | Optional. 2GIS Places API key: the rating in the competitor list | platform.2gis.ru → keys | Delete the key in the cabinet and create a new one |
| `TELEGRAM_BOT_TOKEN` | The bot's password. Looks like `1234567890:AA…` | @BotFather → `/newbot` | @BotFather → `/revoke`, then put the new token in `.env` |
| `YCLIENTS_PARTNER_TOKEN` | Developer token of the YCLIENTS account | YCLIENTS → Интеграции → Аккаунт разработчика → Настройки аккаунта → «Токен партнера» | Ask YCLIENTS support to reissue it |
| `YCLIENTS_USER_TOKEN` | Token of the application's system user, with no finance rights | YCLIENTS → Мои приложения → Доступ к API → «User Token» | Disconnect the application from the branch and create a new one |
| `YCLIENTS_CLIENT_SALT` | 16 or more random characters. The report tool uses it to turn client IDs into hashes | run `openssl rand -hex 24`; new for every client | Generate a new one; stored report history then counts returning clients from scratch |
| Google key file | Not a variable but a file: `secrets/google-sa.json`, the service-account key | Google Cloud → IAM & Admin → Service Accounts → Keys → Add key → JSON | Delete the key there, add a new one, replace the file |

`GOOGLE_APPLICATION_CREDENTIALS` tells the tools where that file sits inside the container. Leave it as `/run/secrets/google-sa.json`.

## Identifiers

Not secret, but wrong values send messages to the wrong place or nowhere.

| Variable | What it is | Where to get it |
|---|---|---|
| `TELEGRAM_ALLOWED_USERS` | Numeric Telegram IDs allowed to talk to the bot, separated by commas. The client's ID, plus yours during the first week | each person: @userinfobot → Start |
| `TELEGRAM_HOME_CHANNEL` | Chat that receives the scheduled messages. The client's numeric ID. Knowledge cards are written only from messages sent by this ID (docs/CARDS.md) | same as above |
| `SECRETARY_OWNER_ID` | Optional. The client's numeric ID, only when the scheduled messages go to a different chat than his own | same as above |
| `OPERATOR_ALERT_CHAT` | Your own chat for failure notices and the weekly cost line. A private group with you and the bot; the ID is a negative number | send `/start` in that group, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and read `"chat":{"id":…}`. Details in SETUP_VM.md §7 |
| `SECRETARY_SHEET_ID` | The client's Google Sheet. Empty means tasks stay local until you set it | the long part of the sheet address between `/d/` and `/edit` |

## Behaviour

| Variable | Values | Default | What it does |
|---|---|---|---|
| `YCLIENTS_MODE` | `mock`, `live`, `browser`, `feed`, `blocked` | `mock` | `mock` answers with labelled test data, `live` reads the real account through the API, `browser` reads files of totals from an outside collector while the API is not available ([YCLIENTS_BROWSER.md](YCLIENTS_BROWSER.md); no tokens needed), `feed` uses the daily results the franchise's own bot posts in Telegram ([DAILY_FEED.md](DAILY_FEED.md); no tokens needed), `blocked` simulates an outage for testing |
| `AUDIO_KEEP_DAYS` | a number of days | `7` | How long a copy of each voice message is kept for debugging. `0` keeps none |
| `HERMES_UID`, `HERMES_GID` | numbers | `1000` | The user and group that own `data/` on the host. Set them only if `id -u` on the server prints something other than 1000 |

## Speech-to-text

Leave these four as they are in `.env.EXAMPLE` unless you change the recogniser or the model.

| Variable | What it is |
|---|---|
| `HERMES_LOCAL_STT_COMMAND` | The command Hermes runs for each voice message |
| `STT_BINARY` | Path to the recogniser inside the container (`stt/transcribe-cli` on the host) |
| `STT_MODEL` | Path to the speech model inside the container (`stt/gigaam-v3-e2e-rnnt-Q8_0.gguf` on the host) |
| `STT_ARGS` | Arguments passed to the recogniser. The transcript is read from the `-o` file, so keep `-o {out}` |

## Per-client checklist

A new client needs a new value for every line here. Nothing is shared between clients.

- [ ] `OPENROUTER_API_KEY`, with a credit limit
- [ ] Optional: `YANDEX_MAPS_API_KEY` and `DGIS_API_KEY` for the competitor list ([COMPETITORS.md](COMPETITORS.md))
- [ ] `TELEGRAM_BOT_TOKEN`
- [ ] `TELEGRAM_ALLOWED_USERS` and `TELEGRAM_HOME_CHANNEL`
- [ ] `OPERATOR_ALERT_CHAT`
- [ ] `SECRETARY_SHEET_ID`, and the sheet shared with the service-account email as Editor
- [ ] `secrets/google-sa.json`
- [ ] `YCLIENTS_PARTNER_TOKEN`, `YCLIENTS_USER_TOKEN`, and `YCLIENTS_MODE=live` (or `YCLIENTS_MODE=browser` and no tokens while the API is not available)
- [ ] `YCLIENTS_CLIENT_SALT`
- [ ] Branch IDs in `data/local/client.yaml` (these are settings, not environment)

## After changing `.env`

```bash
# recreate the container so it picks up the new values
docker compose up -d
# confirm it started cleanly
docker compose logs --since 2m
```

How to change the key, the model or the effort on a running install: see "Changing the key, the model or the effort" in [SETUP_VM.md](SETUP_VM.md), section 12.
