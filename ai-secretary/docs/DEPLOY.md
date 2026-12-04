# Deploying and moving the AI Secretary

This is the operator's guide for two jobs: moving a running assistant to another machine, and setting one up for a new client. One assistant serves one client. The full first-time walkthrough on a Mac, with every check, is in [SETUP_VM.md](SETUP_VM.md); this guide is the short route once you have done that once.

Commands in `old$` blocks run on the machine the assistant is leaving, `srv$` blocks on the target server.

---

## 1. Prerequisites

### The server

| Need | Minimum | Note |
|---|---|---|
| Linux with Docker | Ubuntu 22.04 or 24.04 | x86-64 or arm64 both work |
| CPU and memory | 2 cores, 4 GB | 8 GB while the Hermes image builds |
| Disk | 20 GB free | images, speech model, backups |
| Always on | yes | the bot uses long polling; a server that sleeps sends no morning plan |
| Outbound HTTPS | `openrouter.ai`, `api.telegram.org`, `sheets.googleapis.com`, `oauth2.googleapis.com`, `api.yclients.com` | plus GitHub, Docker Hub and huggingface.co during setup |
| Inbound ports | none | no domain or certificate is needed |

### What you prepare (operator)

| Item | Where | One per client? |
|---|---|---|
| OpenRouter API key with a credit limit | openrouter.ai/keys | yes, so cost is measured per client |
| Telegram bot | @BotFather → `/newbot`, then `/setprivacy` → Enable | yes |
| Your alert chat ID | a private group with you and the bot | yes |
| Google service-account key (JSON) | Google Cloud → Service Accounts → Keys | one per client is safer |

### What the client gives you

| Item | How he gets it |
|---|---|
| His numeric Telegram ID | @userinfobot → Start |
| An empty Google Sheet, shared with the service-account email as Editor | message 2 in the PRD's First launch section |
| YCLIENTS branch IDs, User Token and partner token | message 1 in the PRD's First launch section |
| His time zone and the times for the morning plan and evening summary | ask him |
| Names the assistant should know: staff, partners, suppliers | ask him, or let the first conversation collect them |

Without YCLIENTS tokens the assistant still runs: reports use test data until you switch `YCLIENTS_MODE` to `live`. If the client's account has no API access yet, `browser` mode gives the weekly and monthly reports from files written by an outside collector: [YCLIENTS_BROWSER.md](YCLIENTS_BROWSER.md).

---

## 2. How to move this agent

The whole state of one assistant is four things in the project folder: `data/`, `.env`, `secrets/` and the speech model in `stt/`. Moving means packing them, unpacking on the new server and starting there.

**Rule:** never run the same bot in two places. Two instances polling one bot token knock each other out.

### On the new server, before the move

Do steps 1 to 4 of the Quick start below (Docker, code, images, speech). Do not create `.env` and do not start anything.

### Move

```bash
# stop the assistant so nothing changes while you pack
old$ cd ~/Businesmen_agents/ai-secretary && docker compose stop
# pack data, settings, secrets and the speech model; leave the recogniser binary out
old$ tar czf secretary-state.tgz --exclude=stt/transcribe-cli data .env secrets stt
# send the archive to the new server
old$ scp secretary-state.tgz user@new-server:~/Businesmen_agents/ai-secretary/

# unpack it in the project folder
srv$ cd ~/Businesmen_agents/ai-secretary && tar xzf secretary-state.tgz
# confirm the recogniser built on this server and the model are both there
srv$ ls -l stt/transcribe-cli stt/gigaam-v3-e2e-rnnt-Q8_0.gguf
# build and start
srv$ docker compose up -d --build
# check that the schedules came across
srv$ docker compose exec secretary hermes cron list
# check that tasks reach the sheet; delete the test row afterwards
srv$ docker compose exec secretary secretary-ops sheet-test
```

The recogniser `transcribe-cli` is left out on purpose. It is compiled for one kind of processor: a VM on an Apple Silicon Mac is arm64, most servers are x86-64, and the file from one will not run on the other. Build it on the new server (Quick start step 4). The model file works anywhere.

### After the move

1. Send the bot a voice message and check the reply.
2. Wait for the next scheduled message to arrive from the new server.
3. Only then remove the old copy: `docker compose down` on the old machine, and delete the VM or folder when you are sure.
4. Set up the nightly backup on the new server (Quick start step 8).

If the move fails, start the old one again with `docker compose up -d`. Nothing was deleted there.

---

## 3. Quick start: a new client on a fresh server

About 40 minutes, most of it builds. Have the items from section 1 ready.

```bash
# 1. Docker: install it, let your user run it, set the clock to the client's time zone
srv$ curl -fsSL https://get.docker.com | sudo sh
srv$ sudo usermod -aG docker $USER && newgrp docker
srv$ sudo timedatectl set-timezone Europe/Moscow

# 2. Code: download it and create the folders that hold client data (git ignores them)
srv$ git clone https://github.com/martynovartem-alt/Businesmen_agents ~/Businesmen_agents
srv$ cd ~/Businesmen_agents/ai-secretary && mkdir -p data/hermes data/local secrets stt

# 3. Images: build Hermes at the pinned release, then the secretary on top (10 to 25 minutes)
srv$ docker build -t hermes-agent:v2026.9.24 https://github.com/NousResearch/hermes-agent.git#v2026.9.24
srv$ docker compose build

# 4. Speech: build the recogniser for this server's processor and download the Russian model
srv$ sudo apt-get update && sudo apt-get install -y build-essential cmake git ffmpeg
srv$ git clone https://github.com/handy-computer/transcribe.cpp ~/transcribe.cpp
srv$ cd ~/transcribe.cpp && cmake -B build-static -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DCMAKE_EXE_LINKER_FLAGS="-static" && cmake --build build-static -j2 --target transcribe-cli
srv$ cp build-static/bin/transcribe-cli ~/Businesmen_agents/ai-secretary/stt/
srv$ cd ~/Businesmen_agents/ai-secretary/stt && curl -L -O https://huggingface.co/handy-computer/gigaam-v3-e2e-rnnt-gguf/resolve/main/gigaam-v3-e2e-rnnt-Q8_0.gguf
# (if the build above stops with "Killed signal terminated program cc1plus", the server ran out of memory: rerun that line with -j1)
# the checksum must be 78d63b47723b7f8d78c6113a6ef983b5a86e2a86f6c273e1f5cb6967b1c4467a
srv$ sha256sum gigaam-v3-e2e-rnnt-Q8_0.gguf

# 5. Secrets: put the Google key in place and fill in .env
srv$ cd ~/Businesmen_agents/ai-secretary
#    (copy the service-account JSON to secrets/google-sa.json first, with scp)
srv$ chmod 600 secrets/google-sa.json
srv$ cp .env.EXAMPLE .env && chmod 600 .env && nano .env

# 6. Client settings: time zone, YCLIENTS branch IDs, and the names he gave you
srv$ cp config/client.example.yaml data/local/client.yaml && nano data/local/client.yaml
srv$ cp config/glossary.example.yaml data/local/glossary.yaml && nano data/local/glossary.yaml

# 7. Start, create the schedules, and run the checks
srv$ docker compose up -d
srv$ docker compose exec secretary bash /opt/secretary/scripts/create_cron.sh
srv$ docker compose exec secretary secretary-ops sheet-test
srv$ docker compose exec secretary secretary-ops yclients-check
srv$ docker compose exec secretary secretary-ops finance-refused

# 8. Backup: run the backup script every night at 03:30
srv$ chmod +x scripts/backup.sh
srv$ (crontab -l 2>/dev/null; echo "30 3 * * * $HOME/Businesmen_agents/ai-secretary/scripts/backup.sh >> $HOME/backup.log 2>&1") | crontab -
```

### What to put in `.env` (step 5)

| Variable | Value |
|---|---|
| `OPENROUTER_API_KEY` | the key made for this client |
| `TELEGRAM_BOT_TOKEN` | this client's bot |
| `TELEGRAM_ALLOWED_USERS` | the client's numeric ID, plus yours for the first week |
| `TELEGRAM_HOME_CHANNEL` | the client's numeric ID |
| `SECRETARY_SHEET_ID` | the long part of his sheet's address, between `/d/` and `/edit` |
| `YCLIENTS_MODE` | `live` once you have tokens, `browser` with a collector and no API, otherwise `mock` |
| `YCLIENTS_PARTNER_TOKEN`, `YCLIENTS_USER_TOKEN` | from the client |
| `YCLIENTS_CLIENT_SALT` | output of `openssl rand -hex 24`; new for every client |
| `OPERATOR_ALERT_CHAT` | your alert chat ID |

Every variable, with where to get it and what to do if it leaks, is in [ENV.md](ENV.md).

### Then

1. The client presses Start in the bot and says hello. The assistant introduces itself, confirms the times and asks for names.
2. If his times differ from 09:00, 11:00 on weekends and 22:00, he tells the assistant and it changes the schedule.
3. Check his own monthly report against the assistant's with `secretary-ops fixture-check` (SETUP_VM.md §13).
4. Send him the user guide: [USER_GUIDE_RU.md](USER_GUIDE_RU.md).
5. Watch `hermes cron list` and your alert chat for the first three days. Remove your ID from `TELEGRAM_ALLOWED_USERS` after a week.

### Limits to know before you sell

- **One client per server for now.** `docker-compose.yml` fixes the container name, so two copies on one host collide. Give each client his own server or VM, or change `container_name` and `image` per copy.
- **YCLIENTS only.** A client on another booking system gets the task features but no reports.
- **Russian speech only.** The speech model is Russian.
- **Idea brainstorming with market research is off.** See `skills-p1/README.md` before promising it.
- **Legal support is a checked draft, not a lawyer.** Nobody with a licence reads the answers. It answers questions only: contracts, claims and documents as input are not built yet. Read "What the checks do not cover" in [LEGAL.md](LEGAL.md) before promising it.
- **Cost is not yet measured.** The first client's month sets the real number. A legal answer is planned at about $1.50 and has a daily limit of its own in `client.yaml`.

---

## 4. How-to for the user

The client's guide is in Russian, in [USER_GUIDE_RU.md](USER_GUIDE_RU.md). Send it as it is, or paste it into Telegram. It covers how to give tasks, how to answer the morning and evening messages, how to change the times, where to see everything, and what to do when the assistant is silent.
