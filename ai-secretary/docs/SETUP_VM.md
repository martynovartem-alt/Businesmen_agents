# Setup guide: AI Secretary on a VM on the Mac

This guide takes you from an empty Mac to a running assistant in Telegram, then to switch-over onto the client's own accounts. Follow it top to bottom. Commands in `mac$` blocks run on the Mac, `vm$` blocks inside the VM.

Time: about 1.5–2 hours the first time, most of it waiting for builds.

---

## 0. What you need before you start

| Item | Where it comes from | Used for |
|---|---|---|
| OpenRouter API key, created only for this agent | openrouter.ai/keys → Create key; set a credit limit on the key (target ceiling $100 a month) and add credits to the account | the model |
| Telegram bot token | @BotFather → `/newbot` | the bot |
| Your numeric Telegram ID | @userinfobot → Start | allow-list during testing, alert chat |
| Google service-account JSON key | you already have it | writing the task sheet |
| A Google Sheet for development | sheets.new in your own Google account | tasks and report copies |
| YCLIENTS tokens (later) | switch-over step 13 | live reports; until then reports run on mock data |

**Network.** The VM needs outbound HTTPS to `openrouter.ai`, `api.telegram.org`, `sheets.googleapis.com`, `oauth2.googleapis.com`, `api.yclients.com`, plus GitHub, Docker Hub, ghcr.io and huggingface.co during setup. Check that OpenRouter is reachable from where the Mac sits before going further:

```bash
# ask OpenRouter for its model list and print only the HTTP status code
mac$ curl -s -o /dev/null -w "%{http_code}\n" https://openrouter.ai/api/v1/models
# 200 = reachable. 403 or a timeout = blocked from this location; stop and sort this out first.
# The key itself is checked at first start: a wrong key shows as a 401 error in `docker compose logs`.
```

---

## 1. Prepare the Mac (it must never sleep)

The assistant runs on long polling, so the Mac has to stay on, awake and online around the clock.

```bash
# turn off every kind of sleep: system, disk, standby and Power Nap
mac$ sudo pmset -a sleep 0 disksleep 0 standby 0 powernap 0
mac$ sudo pmset -a autorestart 1        # power back on after a power cut (desktop Macs)
mac$ sudo pmset -a womp 1               # wake on network
# show the current settings to confirm the lines above took effect
mac$ pmset -g | grep -E "sleep|autorestart"
```

Also: System Settings → Energy (or Battery → Options on a laptop) → turn on "Prevent automatic sleeping when the display is off". A laptop must stay on power with the lid open.

---

## 2. Create the VM (Multipass, Ubuntu 24.04)

Multipass gives a headless Ubuntu VM with one command and works on both Apple Silicon and Intel Macs.

```bash
# install Multipass, the tool that runs Ubuntu VMs on a Mac
mac$ brew install --cask multipass
# create and start an Ubuntu 24.04 VM named "secretary" with 4 CPUs, 8 GB of memory and a 40 GB disk
mac$ multipass launch 24.04 --name secretary --cpus 4 --memory 8G --disk 40G
# show the VM's state, IP address and resources
mac$ multipass info secretary
```

8 GB of memory is for building the Hermes image; after the first build you can lower it (`multipass stop secretary && multipass set local.secretary.memory=4G && multipass start secretary`).

### Start the VM automatically when the Mac boots

Multipass does not restart VMs after a reboot by itself. Add a launch daemon:

```bash
# write a launch daemon file that retries "multipass start secretary" for up to 5 minutes after boot
mac$ sudo tee /Library/LaunchDaemons/com.secretary.vm.plist >/dev/null <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.secretary.vm</string>
  <key>ProgramArguments</key>
  <array><string>/bin/sh</string><string>-c</string>
    <string>for i in $(seq 1 30); do /usr/local/bin/multipass start secretary &amp;&amp; exit 0; sleep 10; done; exit 1</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>StandardErrorPath</key><string>/var/log/secretary-vm.log</string>
</dict></plist>
EOF
# register the daemon so it runs at every boot
mac$ sudo launchctl load -w /Library/LaunchDaemons/com.secretary.vm.plist
```

Test it once: restart the Mac, wait two minutes, then `multipass list` should show `secretary  Running`.

---

## 3. Install Docker inside the VM

```bash
# open a shell inside the VM
mac$ multipass shell secretary
# download and run Docker's official install script
vm$ curl -fsSL https://get.docker.com | sudo sh
# let the ubuntu user run docker without sudo
vm$ sudo usermod -aG docker ubuntu
# leave the VM so the new group membership applies at the next login
vm$ exit
# log back in
mac$ multipass shell secretary
# run a test container to confirm Docker works, then remove it
vm$ docker run --rm hello-world
# set the VM clock to Moscow time, which the schedules use
vm$ sudo timedatectl set-timezone Europe/Moscow
```

Docker starts on boot by default (`systemctl is-enabled docker` → enabled), and the container uses `restart: unless-stopped`, so the chain Mac boot → VM → Docker → assistant comes back by itself.

---

## 4. Put the code on the VM

The code lives in the `ai-secretary/` folder of the repository:

```bash
# download the repository into the home folder
vm$ git clone https://github.com/martynovartem-alt/Businesmen_agents ~/Businesmen_agents
# go to the project folder
vm$ cd ~/Businesmen_agents/ai-secretary
# create the folders for client data, secrets and the speech model
vm$ mkdir -p data/hermes data/local secrets stt
```

Everything below runs from `~/Businesmen_agents/ai-secretary`. The four folders you just made hold the client's data, the secrets and the speech model. Git ignores them, and nothing in them is ever committed.

---

## 5. Build the images

Step 1 builds the official Hermes Agent image at the pinned release tag (10–25 minutes). Step 2 adds the secretary tools on top.

```bash
# go to the project folder
vm$ cd ~/Businesmen_agents/ai-secretary
# build the official Hermes Agent image from its GitHub source at release v2026.9.24
vm$ docker build -t hermes-agent:v2026.9.24 https://github.com/NousResearch/hermes-agent.git#v2026.9.24
# build the secretary image on top of it
vm$ docker compose build
```

To upgrade Hermes later, change the tag in both `docker-compose.yml` and `docker/Dockerfile`, build on a copy first, and follow §12.

---

## 6. Speech-to-text: transcribe.cpp + GigaAM-v3 e2e-rnnt (runs inside the VM, no audio leaves it)

Model: `gigaam-v3-e2e-rnnt-Q8_0.gguf` from [handy-computer/gigaam-v3-e2e-rnnt-gguf](https://huggingface.co/handy-computer/gigaam-v3-e2e-rnnt-gguf). It is Russian-only, with punctuation and casing, 274 MB. It is already downloaded on the Mac in LM Studio's folder, so copy it into the VM; nothing is re-downloaded.

The file is copied, not mounted. A Multipass mount can appear after Docker has already started the container at boot, which would leave voice broken after a Mac restart. LM Studio could also move or delete the file. The `stt/` folder next to the code is what moves to the client's server later.

```bash
# copy the speech model file from the Mac into the VM's stt/ folder
mac$ multipass transfer ~/.lmstudio/models/handy-computer/gigaam-v3-e2e-rnnt-gguf/gigaam-v3-e2e-rnnt-Q8_0.gguf \
       secretary:/home/ubuntu/Businesmen_agents/ai-secretary/stt/
# print the file's checksum to confirm the copy is intact
vm$ cd ~/Businesmen_agents/ai-secretary/stt && sha256sum gigaam-v3-e2e-rnnt-Q8_0.gguf
# must print 78d63b47723b7f8d78c6113a6ef983b5a86e2a86f6c273e1f5cb6967b1c4467a
```

Build the recogniser natively in the VM as a fully static binary. The container has an older system library (glibc) than the VM, so a normally linked binary fails inside it with `version 'GLIBC_2.xx' not found`; `-static` removes that dependency:

```bash
# install the compiler, CMake, git and ffmpeg
vm$ sudo apt-get update && sudo apt-get install -y build-essential cmake git ffmpeg
# download the transcribe.cpp source
vm$ git clone https://github.com/handy-computer/transcribe.cpp ~/transcribe.cpp
# configure a fully static release build and compile only the command-line recogniser
vm$ cd ~/transcribe.cpp && cmake -B build-static -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DCMAKE_EXE_LINKER_FLAGS="-static" \
      && cmake --build build-static -j2 --target transcribe-cli
# confirm it is static: must print "not a dynamic executable"
vm$ ldd build-static/bin/transcribe-cli
# copy the finished binary next to the model
vm$ cp build-static/bin/transcribe-cli ~/Businesmen_agents/ai-secretary/stt/
```

The build compiles two files at a time (`-j2`) on purpose. With a bare `-j` it compiles everything at once, runs out of memory and stops with `c++: fatal error: Killed signal terminated program cc1plus`. If you still see that message, run the same `cmake --build` line again with `-j1`; it continues from where it stopped. Lines starting with `warning:` are harmless.

Check it on a real voice note from the client (copy one in with `multipass transfer`):

```bash
# go to the stt folder
vm$ cd ~/Businesmen_agents/ai-secretary/stt
# convert the voice note to the 16 kHz mono WAV the recogniser expects
vm$ ffmpeg -loglevel error -i ~/voice-note.ogg -ar 16000 -ac 1 /tmp/t.wav
# transcribe it in Russian and write the text to /tmp/t.txt
vm$ ./transcribe-cli -m gigaam-v3-e2e-rnnt-Q8_0.gguf --language ru --timestamps none -q -o /tmp/t.txt /tmp/t.wav > /dev/null
# print the transcript
vm$ cat /tmp/t.txt        # one line of punctuated Russian text
```

Two things to know:
- `transcribe-cli` prints headers and a token-by-token dump on stdout. The transcript is taken from the `-o` file, which is what `transcribe.sh` and the default `STT_ARGS` in `.env` do. Don't change that to read stdout.
- Measured on 2026-11-21 on the first client's recordings: 9× faster than real time on 4 CPU cores. A 13.5-minute interview took under 2 minutes, and long audio is split into 25-second windows internally. YCLIENTS comes out as "Юклайнс", "реклайнс" or "Yuquince", and the glossary fixes these back to YCLIENTS.

---

## 7. Telegram

1. @BotFather → `/newbot` → name it (e.g. "Мой секретарь") → copy the token.
2. @BotFather → `/setprivacy` → your bot → **Enable** (it should never read groups).
3. @userinfobot → copy your numeric ID.
4. **Alert chat for you:** create a private Telegram group with only you and the bot. This becomes `OPERATOR_ALERT_CHAT`. To read its ID:
   - In the group, send `/start`. An ordinary message will not do: with privacy enabled (step 2) a bot in a group sees only commands.
   - Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser, with your token in place of `<TOKEN>`.
   - Find `"chat":{"id":-1234567890,"title":"<your group>"`. The number after `"id":`, with its minus sign, is the chat ID.
   - The same reply shows `"from":{"id":…}`: that is your own numeric ID, the one step 3 asks for.

   If the page shows `"result":[]`, remove the bot from the group, add it again, send `/start` and reload. If it shows an error with "Conflict", the assistant is already running and is reading the messages itself: `docker compose stop`, send `/start`, reload the page, then `docker compose up -d`.

   Two cautions. The address contains the bot token, so never paste it into a chat or a document; if you do, replace the token with `/revoke` in @BotFather. And a group ID that does not start with `-100` belongs to a basic group: Telegram changes the ID if the group is later upgraded to a supergroup (for example when you make its history visible to new members), and alerts then stop until you read the new ID.

During testing you are the "owner": `TELEGRAM_ALLOWED_USERS` and `TELEGRAM_HOME_CHANNEL` are your own ID.

---

## 8. Google Sheet

The assistant writes to the sheet as a "robot" Google account, the service account. You need three things: the robot's address, a sheet shared with that address, and the robot's key file on the VM.

**Step 1. Find the key file and the robot's address.** The key is the JSON file you downloaded from Google Cloud (IAM & Admin → Service Accounts → your account → Keys → Add key → JSON). Its name looks like `<project>-<12 characters>.json`, and by default it lands in `~/Downloads`. The robot's address is the `client_email` line inside it:

```bash
# print the robot's address from the key file (run on the Mac; use your file's path)
mac$ grep client_email ~/Downloads/<your-key-file>.json
# prints something like:  "client_email": "name@project.iam.gserviceaccount.com",
```

**Step 2. Create the sheet.** Open `sheets.new` in a browser while signed in to your own Google account. Name it, for example "Секретарь — задачи". Leave it empty.

**Step 3. Share it with the robot.** In the sheet, click **Share** (top right). Paste the robot's address from step 1. Set the role to **Editor**. Untick "Notify people". Confirm. Leave general access as "Restricted".

**Step 4. Copy the sheet ID.** It is the long part of the sheet's address between `/d/` and `/edit`:

```
https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit
                                       └──────────── this part ────────────┘
```

You paste it into `SECRETARY_SHEET_ID` in §9.

**Step 5. Put the key on the VM.** The assistant expects it at `secrets/google-sa.json`:

```bash
# copy the key from the Mac into the VM's secrets folder, renaming it on the way
mac$ multipass transfer ~/Downloads/<your-key-file>.json secretary:/home/ubuntu/Businesmen_agents/ai-secretary/secrets/google-sa.json
# make the key readable only by you
vm$ chmod 600 ~/Businesmen_agents/ai-secretary/secrets/google-sa.json
# confirm it arrived and is the right account
vm$ grep client_email ~/Businesmen_agents/ai-secretary/secrets/google-sa.json
```

The key file works like a password. Keep it out of the repository, chats and email. If it is ever exposed, delete that key in Google Cloud and add a new one; the robot's address stays the same, so the sharing in step 3 keeps working.

**Check.** After the assistant starts (§10), `secretary-ops sheet-test` writes one test task to the sheet. If it fails with a permission error, the sheet is not shared with the address from step 1, or the ID in `.env` is wrong.

The tool creates the tabs (Задачи, День, Неделя, Месяц, Идеи, hidden `_meta`) and header rows itself on first start. Do not build columns by hand.

---

## 9. Configure

```bash
# go to the project folder
vm$ cd ~/Businesmen_agents/ai-secretary
# create your .env from the example and make it readable only by you
vm$ cp .env.EXAMPLE .env && chmod 600 .env
# open it in an editor and fill in the values listed below
vm$ nano .env
```

Fill in: `OPENROUTER_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS`, `TELEGRAM_HOME_CHANNEL`, `SECRETARY_SHEET_ID`, `OPERATOR_ALERT_CHAT`, and `YCLIENTS_CLIENT_SALT` (`openssl rand -hex 24`). Leave `YCLIENTS_MODE=mock` until switch-over.

`YCLIENTS_CLIENT_SALT` must be 16 or more random characters. Leave `SECRETARY_SHEET_ID` empty to run without a sheet: tasks are then kept locally and copied to the sheet once you set it.

The model is set in `config.yaml` (`model.default`); the repo default is `anthropic/claude-haiku-5.5`. To change the key, the model or the effort later, see "Changing the key, the model or the effort" in section 12.

Secrets stay in this one file. The container reads them from its environment, and the start-up script copies none of them anywhere.

Client settings and the glossary are created in `data/local/` on first start from the examples in `config/`. The example glossary holds only the booking system's name. The client's own names (staff, partners, suppliers, brands) are client data: add them to `data/local/glossary.yaml` on the VM, never to the repo. You can create both files now instead:

```bash
# create the client settings file from the example
vm$ cp config/client.example.yaml data/local/client.yaml
# create the glossary file from the example
vm$ cp config/glossary.example.yaml data/local/glossary.yaml
```

---

## 10. Start it

```bash
# go to the project folder
vm$ cd ~/Businesmen_agents/ai-secretary
# start the assistant in the background
vm$ docker compose up -d
# follow the log output live
vm$ docker compose logs -f          # wait for "secretary: profile installed" and the Telegram gateway start; Ctrl-C to leave
```

Then, one time:

```bash
# sheet: write a test task, mark it снята; then delete that row in the sheet by hand
# (docker compose exec runs as root; secretary-ops switches to the data folder's owner by itself)
vm$ docker compose exec secretary secretary-ops sheet-test

# scheduled messages: 09:00 weekdays, 11:00 weekends, 22:00 daily, monthly report on the 1st
vm$ docker compose exec secretary bash /opt/secretary/scripts/create_cron.sh

# config sanity
# check that config.yaml is valid
vm$ docker compose exec secretary hermes config check
# list the tool servers Hermes can see (tasks and booking_reports)
vm$ docker compose exec secretary hermes mcp list
```

Now open the bot in Telegram, press **Start** and say "привет". The assistant runs its first conversation (what it does, the times, names for the glossary). Then dictate a voice message with a few tasks.

### Daily backup

```bash
# make the backup script executable
vm$ chmod +x ~/Businesmen_agents/ai-secretary/scripts/backup.sh
# schedule it to run every night at 03:30 and append its output to ~/backup.log
vm$ (crontab -l 2>/dev/null; echo "30 3 * * * /home/ubuntu/Businesmen_agents/ai-secretary/scripts/backup.sh >> /home/ubuntu/backup.log 2>&1") | crontab -
```

Backups go to `~/backups/ai-secretary` inside the VM and are kept 14 days. For a copy outside the VM, add `multipass transfer` or rsync to the Mac in the same cron line.

---

## 11. Verify (before showing anything to the client)

| Check | How | Expected |
|---|---|---|
| Unit and acceptance tests | `docker compose exec secretary sh -c "cd /opt/secretary/tools && /opt/secretary/venv/bin/python -m pip install -q pytest && /opt/secretary/venv/bin/python -m pytest -q -p no:cacheprovider"` | all pass (the start-up hook tests are skipped inside the image) |
| Tools visible to Hermes | `docker compose exec secretary hermes mcp test tasks` and `... hermes mcp test booking_reports` | "Connected", 11 and 4 tools |
| Voice capture (acceptance 1) | read a seven-item to-do list aloud into the bot | one confirmation line with 7 items; 7 rows in Задачи |
| Free-speech updates | "корт оплатил, встречу перенеси на пятницу" | statuses сделана / перенесена in the sheet |
| Evening summary | `docker compose exec secretary hermes cron run <evening job id>` (ids in `hermes cron list`) | message arrives; not-done items are numbered |
| Answer by number, in two messages | reply "1 завтра", then in a second message "2 снять" | the second message drops the task that was number 2 in the list, not the one that moved up |
| Asking about another day | "что у меня на завтра?" | a list; today's tasks keep their date and status in the sheet |
| Morning plan on schedule (acceptance 2) | wait for 09:00 five weekdays in a row | arrives within 5 minutes each day; `hermes cron list` shows last status ok |
| Test data is labelled | ask "какая загрузка сегодня?" while `YCLIENTS_MODE=mock` | the answer says "тестовые данные"; locations end with "(тест)" |
| Formula stays text | send the task `=1+1 проверить` | the cell in Задачи shows `=1+1 проверить`, not `2` |
| Allow-list (acceptance 8) | message the bot from another Telegram account | no reply |
| Outage (acceptance 10) | set `YCLIENTS_MODE=blocked` in `.env`, `docker compose up -d`, ask "какая загрузка сегодня?" | "данные недоступны", no numbers; set back to `mock` |
| Google outage | set `SECRETARY_SHEET_ID` to a wrong ID, restart, dictate a task, set it back, restart, dictate another | both tasks end up in the sheet |
| Run traces (acceptance 9) | `docker compose exec secretary hermes sessions list` and open one | full trace: input, tool calls, output, tokens |
| PII (acceptance 6) | `docker compose exec secretary secretary-ops pii-scan /opt/data/sessions` | "nothing found" |

---

## 12. Day-to-day operations

```bash
# go to the project folder
vm$ cd ~/Businesmen_agents/ai-secretary
vm$ docker compose ps                         # running?
vm$ docker compose logs --since 1h            # recent logs
vm$ docker compose restart                    # restart
vm$ docker compose exec secretary hermes cron list        # last run / status per job
vm$ docker compose exec secretary secretary-ops stats     # capture days, corrections, unsent sheet writes
```

- **Change code or skills:** edit in git, `git pull` on the VM, `docker compose up -d --build`. Skills and SOUL.md are refreshed from the image on every start; `config.yaml` in `data/hermes/` is kept (edit it there; to take the repo version again delete `data/hermes/.secretary-config-installed` and restart).
- **Skills the agent writes itself** land in `data/hermes/skills/` next to the core ones. Review them weekly: `ls -lt data/hermes/skills/` and diff anything new. The core skills are replaced from the image on every start, so an edit the agent makes to one of them does not survive a restart.
- **Booking numbers, frozen or live.** A period that is over (yesterday, last week, last month) is computed once, stored, and always answered with the same numbers; its rows are written to the sheet once. A period still running (today, this week, this month) is computed fresh on every question and the answer says "на HH:MM"; it is never written to the sheet. So the День row for a day appears the next morning, with that day's final numbers. To recompute a finished period after changing a formula, use `secretary-ops fixture-check` or delete its line from `data/local/data/reports.db`.
- **"Отчёт недоступен: missing field ..."** in live mode means a booking record did not have a field the reports need. The tool refuses to guess. Check the field names in `tools/src/secretary_tools/yclients/source.py` (`LiveSource`) against the YCLIENTS API and fix them there.
- **Writing a skill, changing one, or bringing one from another Hermes:** [SKILLS.md](SKILLS.md).
- **Competitors around a branch** (parked: the skill sits in `skills-p1/` and is not installed) would need one or two free map keys. Keys, the test run and the lines for the live config: [COMPETITORS.md](COMPETITORS.md).
- **Creative sessions** («давай придумаем ...») use a second, stronger model for the writing. Settings, cost, and the two lines to add to the live config on a running install: [CREATIVE.md](CREATIVE.md).
- **Legal support** («можно ли…», «имеет ли право арендодатель…») answers a legal question from the text of the law, with every quote checked by code and the answer attacked by a second model. It adds a tool server, one line in each of the two toolsets of the live config, and a daily spending limit. Install, checks, cost and limits: [LEGAL.md](LEGAL.md).
- **Daily results from the franchise's bot:** `YCLIENTS_MODE=feed` stores the bot's daily Telegram message and builds yesterday's line and the weekly summary from it: [DAILY_FEED.md](DAILY_FEED.md).
- **No YCLIENTS API yet:** `YCLIENTS_MODE=browser` reads weekly and monthly totals from files written by an outside collector. Setup and file format: [YCLIENTS_BROWSER.md](YCLIENTS_BROWSER.md).
- **Market research (idea brainstorm) is off.** The skill is in `skills-p1/`; read `skills-p1/README.md` before turning it on.
- **Upgrade Hermes:** build the new tag, run it on a copy of `data/` with a test bot token, then switch the tag in compose.
- **Cost:** a weekly cost line (`hermes insights --days 7`) arrives in your alert chat on Mondays at 10:00; any time: `docker compose exec secretary hermes insights --days 30`. Keep the credit limit on the OpenRouter key; openrouter.ai/activity shows cost per model and per day. At day 30 read token totals per job type and decide which model each job uses (`cron.model` in `config.yaml` moves scheduled jobs to another model).

### Changing the key, the model or the effort

None of these needs a rebuild: edit a file on the VM, then restart the container.

| What | File | Line | Then run |
|---|---|---|---|
| API key | `.env` | `OPENROUTER_API_KEY=` | `docker compose up -d` |
| Model | `data/hermes/config.yaml` | `model:` → `default:` | `docker compose restart` |
| Effort | `data/hermes/config.yaml` | `agent:` → `reasoning_effort:` | `docker compose restart` |

**Key.** Create the new key at openrouter.ai/keys with a credit limit, then delete the old one there.

```bash
# go to the project folder
vm$ cd ~/Businesmen_agents/ai-secretary
# open the secrets file and replace the value of OPENROUTER_API_KEY
vm$ nano .env
# recreate the container so it reads the new .env (a plain "restart" keeps the old key)
vm$ docker compose up -d
# watch the log: a wrong key shows as a 401 error on the first message
vm$ docker compose logs -f
```

**Model.** Edit the live copy in `data/hermes/`. The `config.yaml` in the project root is only applied on the very first start.

```bash
# open the live config and change model.default to an ID from openrouter.ai/models
vm$ nano data/hermes/config.yaml
# restart so the new model takes effect
vm$ docker compose restart
# confirm the config is still valid
vm$ docker compose exec secretary hermes config check
```

```yaml
model:
  provider: openrouter
  default: "anthropic/claude-haiku-5.5"   # for example "~anthropic/claude-sonnet-latest" or "openai/gpt-6-luna"
```

Pick a model that supports tool calling and has at least 64K of context; Hermes refuses smaller ones at start-up. Test a new model on a real seven-item dictation before trusting it: cheaper models make more mistakes splitting Russian speech into tasks.

**Effort.** How much the model thinks before it answers. Levels: `none`, `minimal`, `low`, `medium`, `high`, `xhigh`. With the line absent the model's own default applies. Higher effort costs more tokens and time.

```bash
# open the live config and add or change the line under "agent:"
vm$ nano data/hermes/config.yaml
# restart so the new level takes effect
vm$ docker compose restart
```

```yaml
agent:
  reasoning_effort: "low"
```

To make a change the default for new installs as well, edit `config.yaml` in the project root too and push it.

---

## 13. Switch-over to the client's accounts (about 20 minutes with him)

**Before the sitting:** the checks in §11 pass on your sheet; `data/local/glossary.yaml` has the names from the interviews; the client has heard the data statement (his data sits on your Mac and in a Google Sheet in his account; message text goes to the model provider; you can read logs when something needs fixing).

**With the client:**
1. **YCLIENTS:** he creates the application's system user with rights to the booking journal and client base only (no finance, cash reports, payroll) and sends you a screenshot of the rights, the branch IDs, the User Token and the partner token.
2. **Google Sheet:** he creates an empty sheet in his Google account, shares it with the service-account email as Editor and with you, and sends the link.
3. **Telegram:** he gets his numeric ID from @userinfobot, sends it, and presses Start in the bot.

**Switch (you):**

```bash
# open the secrets file and change the values listed below
vm$ nano .env
#   TELEGRAM_ALLOWED_USERS=<client_id>,<your_id>     (remove yours at the end of week one)
#   TELEGRAM_HOME_CHANNEL=<client_id>
#   SECRETARY_SHEET_ID=<client's sheet id>
#   YCLIENTS_MODE=live
#   YCLIENTS_PARTNER_TOKEN=...   YCLIENTS_USER_TOKEN=...
vm$ nano data/local/client.yaml            # yclients.companies: {<branch id>: "<location name>", ...}
vm$ mv data/local/data data/local/data-dev # start the client with an empty local store; nothing from development is copied
vm$ docker compose up -d
vm$ docker compose exec secretary secretary-ops yclients-check            # lists masters, pulls one day of bookings
vm$ docker compose exec secretary secretary-ops finance-refused           # must print "refused (good)" for every line
vm$ docker compose exec secretary secretary-ops sheet-test                # test task lands in his sheet; delete the row
vm$ docker compose exec secretary secretary-ops fixture-check --month <YYYY>-02 --csv /data/local/fixtures/report.csv
```

`fixture-check` compares the computed report with the client's own report for the same month (tolerances: return and fill rate ±1 point, average check ±1%, new clients exact). His figures are client data: type them into `data/local/fixtures/report.csv` on the VM in the format of `tools/tests/fixtures/report_example.csv` (the repo copy holds made-up numbers). `finance-refused` passes only if every probe reached a finance endpoint and was refused; "NOT PROVEN" means the probe paths need correcting first. The screenshot does not state the year; ask him. If it fails, adjust the definitions in `data/local/client.yaml` (`reports:`) or in `tools/src/secretary_tools/yclients/metrics.py` until it passes, and write the agreed formulas down.

The memory and onboarding flag from your testing would carry over; reset them so the first conversation runs for the client:

```bash
# stop the assistant, set aside the memory from your testing, and start again
vm$ docker compose stop && mv data/hermes/memories data/hermes/memories-dev && docker compose up -d
```

**First week:** read `hermes cron list` and the alert chat daily for the first three days; remove your ID from `TELEGRAM_ALLOWED_USERS` at the end of the week.

---

## 14. Moving to the client's server (after two months)

On that server (any Linux with Docker): repeat §3–§6 and §9, then copy the state:

```bash
# stop the assistant and pack its data, secrets and speech model into one archive
vm$ docker compose stop && tar czf secretary-state.tgz --exclude=stt/transcribe-cli data .env secrets stt
# copy secretary-state.tgz to the new server, unpack into ~/Businesmen_agents/ai-secretary on that server, then:
# check that the recogniser built on this server in §6 is still in place (the archive does not carry one)
srv$ ls -l stt/transcribe-cli stt/gigaam-v3-e2e-rnnt-Q8_0.gguf
# on the new server: build the images and start the assistant
srv$ docker compose up -d --build
```

The recogniser `transcribe-cli` is left out of the archive on purpose. It is compiled for the processor it was built on: the VM on an Apple Silicon Mac is arm64, and most servers are x86-64, where that file will not run and voice messages would fail. Build it on the new server as in §6. The model file `.gguf` works on any processor and travels in the archive.

Stop the VM on the Mac only after the first morning plan arrives from the new server, so the bot never runs in two places at once (two gateways polling the same token conflict).

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Bot does not answer at all | wrong token, ID not in allow-list, container down | `docker compose logs --since 10m`; check `TELEGRAM_ALLOWED_USERS` is the numeric ID |
| "Conflict: terminated by other getUpdates request" in logs | the same bot token runs somewhere else | stop the other instance |
| Tasks not appearing in the sheet | sheet not shared with the service-account email, wrong ID | `secretary-ops sheet-test` shows the error; `secretary-ops stats` shows how many rows are waiting. Tasks are kept locally and sent when it works |
| Voice messages ignored or empty | STT binary/model path, ffmpeg, `STT_ARGS` missing `-o {out}` | run §6 test inside the container: `docker compose exec secretary bash /opt/secretary/transcribe.sh /path/x.ogg /tmp/o && cat /tmp/o/transcript.txt` |
| Voice fails; log says `version 'GLIBC_2.xx' not found (required by /opt/stt/transcribe-cli)` | the recogniser was built without `-static` and needs a newer system library than the container has | rebuild it as in §6 (the `-DCMAKE_EXE_LINKER_FLAGS="-static"` line), check `ldd` prints "not a dynamic executable", copy it into `stt/`; no restart needed |
| Morning plan missed | Mac asleep, VM stopped, job paused | `pmset -g`, `multipass list`, `hermes cron list`; the alert chat gets failure notices |
| Reports say unavailable | YCLIENTS token, salt shorter than 16 characters, branch IDs, API down, or a field name that does not match the API | `secretary-ops yclients-check` prints the reason |
| Building the recogniser stops with "Killed signal terminated program cc1plus" | the VM ran out of memory while compiling | run the `cmake --build` line again with `-j1`; check memory with `free -h` |
| Container restarts in a loop | bad `config.yaml` | `docker compose logs`; delete `data/hermes/.secretary-config-installed` and restart to restore the repo version |
