# AI Secretary v1

A Telegram secretary for one business owner. It captures tasks by voice and text, sends a morning plan and an evening summary of planned versus done, a weekly digest, and read-only reports from the YCLIENTS booking system in the owner's own layout. It talks only to him, in Russian.

Built on Hermes Agent (pinned v2026.9.24) with a model reached through OpenRouter. The default is Claude Haiku 5.5; any OpenRouter model that supports tool calling can be set in `config.yaml`.

**Setup:** [docs/SETUP_VM.md](docs/SETUP_VM.md) covers creating the VM on a Mac, Docker, keys, launch, verification, switch-over to the client's accounts and moving to his server.

**Deploy and move:** [docs/DEPLOY.md](docs/DEPLOY.md) is the short operator guide: prerequisites, moving a running assistant, a quick start for a new client. The client's own guide, in Russian, is [docs/USER_GUIDE_RU.md](docs/USER_GUIDE_RU.md). Every environment variable is explained in [docs/ENV.md](docs/ENV.md).

**No client data lives in this repo.** The client's glossary, sheet ID, branch IDs, report figures and recordings stay on the host under `data/`, `secrets/` and `stt/`, which git ignores. Names, figures and task lists in the examples and tests are invented or anonymised.

**Competitors around a branch (parked, not installed):** [docs/COMPETITORS.md](docs/COMPETITORS.md): a list with distance and rating from the map services, on request.

**Creative sessions:** [docs/CREATIVE.md](docs/CREATIVE.md): ideas and worked-out texts written by a second, stronger model.

**Knowledge cards:** [docs/CARDS.md](docs/CARDS.md): what the owner says about people, companies and ongoing matters is kept as text files in an Obsidian vault on the server. Facts are written only from his own words, checked against the stored messages, and the assistant asks when it is not sure.

**Changes after the first month of use:** [docs/MONTH_ONE.md](docs/MONTH_ONE.md): days in words resolved by code, notes, repeating tasks, a calculator, messages and rewrites that learn the owner's tone, and no English frame around scheduled messages. Install and check steps are there.

**Legal support (build step 1, legal answers):** [docs/LEGAL.md](docs/LEGAL.md): a legal question is answered by a stronger model from the text of the law, every quote and every counted number is checked by code, and a model from another vendor attacks the answer before the owner sees it. The doc covers how an answer is made, install, first checks, dry-run tests, the delivery check and what the checks do not cover.

**Skills:** [docs/SKILLS.md](docs/SKILLS.md) explains how to write a skill, change one, or bring one over from another Hermes.

**YCLIENTS without the API:** two stand-ins. [docs/DAILY_FEED.md](docs/DAILY_FEED.md): the franchise's own bot posts a daily result in Telegram and the assistant stores it. [docs/YCLIENTS_BROWSER.md](docs/YCLIENTS_BROWSER.md): an outside collector hands over weekly and monthly totals as files.

## How it fits together

```
Owner (Telegram) ──► Hermes gateway ──► secretary agent (SOUL.md + skills)
                         │                 │            │
                  voice: transcribe.sh     │ MCP        │ MCP
                  (GigaAM-v3, local)       ▼            ▼
                                     tasks server   booking_reports server
                                     (SQLite first,   (read-only YCLIENTS,
                                      then the sheet)  totals only)
Hermes cron ──► fresh session per job ──► morning-plan / evening-summary / monthly-report
```

- **Tools the agent has:** the task and report tools, the creative and legal tools, memory, skills and, in chat only, the scheduler. No shell, file, code, browser or web tools (`agent.disabled_toolsets`). The tools are handed to the model directly, not through Hermes' tool-search bridge.
- **Tasks** live in the sheet behind the task tool, never in agent memory. A capture is written to local SQLite and a retry queue before any network call, so an outage, a hung request or a restart cannot lose it.
- **Reports** are counted in code. Client names and phones are dropped at the adapter, and the client ID becomes a salted hash used only for counting. The model sees totals per location and master.
- **Creative and legal work** runs in two further tool servers, each with a stronger model of its own and no access to tasks or reports. The legal server is the only part that reads the web, and only a fixed list of legal sites. The assistant never answers a legal question itself: it relays the tool's text.
- **Fail closed:** a failure of any kind returns "unavailable" with no numbers. In live mode a booking record without a field the reports need fails the whole report and names the field.

## Repo layout

| Path | What |
|---|---|
| `SOUL.md` | Persona and rules (system prompt) |
| `config.yaml` | Hermes settings: model, time zone, toolsets, MCP servers, STT |
| `distribution.yaml` | Hermes profile manifest |
| `skills/` | Installed: `secretary-capture`, `morning-plan`, `evening-summary`, `monthly-report`, `yclients-reports`, `daily-feed`, `daily-results`, `creative-session`, `write-message`, `knowledge-cards`, `legal-support`, `first-run` |
| `collector/` | `secretary_export.py`: the file writer an outside YCLIENTS collector uses in browser mode. Not installed in the image |
| `skills-p1/` | Written but not installed: `idea-brainstorm` (needs web access; see its README) |
| `tools/` | Python package: MCP servers `tasks`, `booking_reports`, `creative`, `legal` and `cards`, glossary fix for STT, `secretary-ops` operator CLI, tests |
| `config/` | Examples of the client settings and glossary |
| `docker/`, `docker-compose.yml` | Image on top of the official Hermes image; start-up hook that installs the profile |
| `scripts/` | `create_cron.sh` (schedules), `backup.sh`, `cost_line.sh`, `legal_delivery_test.sh` (a test, see docs/LEGAL.md) |

## Develop and test without Docker

```bash
# go to the tools folder
cd tools
# create and activate a Python virtual environment
python3 -m venv .venv && . .venv/bin/activate
# install the tools together with their test dependencies
pip install -e ".[dev]"
# run the tests
pytest -q
```

Run a server by hand with mock data: copy `config/client.example.yaml` somewhere, set `data_dir` and `glossary_path` to writable paths, then `SECRETARY_CONFIG=/that/client.yaml secretary-reports-mcp` (stdio MCP).

## Debug

The VM's files are not in a normal Mac folder: Multipass keeps the whole VM as one disk-image file. Look at logs from inside the VM.

```bash
# open a shell inside the VM (run on the Mac)
multipass shell secretary
# go to the project folder
cd ~/Businesmen_agents/ai-secretary
```

**Logs inside the VM**

| What you want to see | Where |
|---|---|
| An image build in progress | only in the terminal where it runs; Docker writes no log file for a build |
| The assistant's live output | `docker compose logs -f` (Ctrl-C to leave) |
| The last hour of it | `docker compose logs --since 1h` |
| Is the container running | `docker compose ps` |
| Hermes' own files: logs, run traces, schedules | `data/hermes/` |
| Last run and status of each scheduled message | `docker compose exec secretary hermes cron list` |
| Full trace of one run | `docker compose exec secretary hermes sessions list`, then open one |
| Tasks database, report store, kept voice messages | `data/local/` |
| Capture days, corrections, sheet writes still waiting | `docker compose exec secretary secretary-ops stats` |
| The nightly backup | `~/backup.log` |

**Logs on the Mac**

| What | Where |
|---|---|
| The boot job that starts the VM | `/var/log/secretary-vm.log` |
| Multipass itself | `/Library/Logs/Multipass/multipassd.log` |

```bash
# show the last 50 lines of the boot job's log (run on the Mac)
sudo tail -50 /var/log/secretary-vm.log
# copy a file from the VM to the Desktop (run on the Mac)
multipass transfer secretary:/home/ubuntu/backup.log ~/Desktop/
```

For symptoms and fixes (bot silent, tasks missing from the sheet, voice ignored, plan missed) see the Troubleshooting table at the end of [docs/SETUP_VM.md](docs/SETUP_VM.md).

## How the tools behave

**Task tool**
- One message, many tasks. A date the tool cannot read is an error, never silently "today".
- IDs (`T-0001`) are allocated locally in one transaction. If the sheet already holds a different task under an ID (local store reset or restored), the new task is renumbered and appended; a sheet row is never overwritten by a different task.
- The morning plan and evening summary give each item a number `n` and record which task each number meant. `last_numbered_list` returns that list, so "2 снять" still means the second task after the first one was moved.
- `morning_plan` rolls undecided items over only for today. Any other day is a read-only view.
- Free text (task, person, idea notes, names) is written to the sheet as forced text, so `=IMPORTDATA(...)` in a task stays text.
- Every tool returns `{"ok": false, "error": ...}` on failure instead of raising.

**Report tool**
- A period that is over is computed once, stored and answered with the same numbers from then on; its rows are appended to the sheet once.
- A period still running is computed live on each call, marked `period_closed: false` with `as_of`, and never written to the sheet. Its final numbers are computed and written by the first report call after it ends. Failed sheet copies are retried by any later call.
- `data_source: "mock"` marks test data; location names carry "(тест)" and the monthly text starts with a test-data line. Only the exact mode `mock` gives mock data; a typo in the mode is "unavailable".

## What has been verified, and how

| What | How | Result |
|---|---|---|
| Tool logic | unit tests (`pytest -q`), plus mutation checks that the review's tests fail when a fix is removed | pass |
| Hermes sees the tools | `hermes mcp test tasks` / `booking_reports` with Hermes v0.21.5 (2026.9.24) and its MCP client 2.0 | connected, 11 and 4 tools |
| Environment Hermes gives the tools | Hermes' own `_interpolate_env_vars` + `_build_safe_env` with an empty sheet ID, then a multi-call session in one server process | works local-only; an unset variable arrives as the literal `${NAME}` and is treated as "not set" |
| Tool surface | Hermes' own resolvers after MCP discovery, for a chat session and for a scheduled job | the model is handed the task and report tools, memory and skills, plus the scheduler in chat; nothing else, also when web, terminal, file or delegation are requested on top |
| Config | `hermes config check` | version current, nothing to migrate |
| Schedules | `scripts/create_cron.sh` against a real Hermes home, twice | five jobs with the right times, skills and failure target; the second run creates nothing |
| Voice hook | Hermes' `transcribe_audio` with `stt.provider: local_command` calling `transcribe.sh` | transcript returned, glossary applied |
| Speech model | transcribe.cpp + `gigaam-v3-e2e-rnnt-Q8_0.gguf` (SHA256 `78d63b47…4467a`) on 18 minutes of real voice notes | punctuated Russian at 9× real time on 4 cores; "YCLIENTS" misspellings fixed, nothing else changed |

## Not verified yet

- **The Docker image and container.** It could not be built where this was written (no access to Docker Hub). Build it on the VM (SETUP §5) and run the §11 checks. The start-up hook is tested outside the image with stand-ins for `id`, `chown` and `s6-setuidgid`.
- **YCLIENTS endpoints and field names** follow a third-party client library: `/records`, `/company/{id}/staff`, `/schedule/...`, `datetime`, `create_date`, `seance_length`, `attendance`, `online`, `services[].cost`. They are isolated in `LiveSource`. With a wrong name the report says "unavailable: missing field ..." rather than showing wrong numbers. Run `secretary-ops yclients-check` first.
- **Metric formulas** are working definitions. The client's own report decides them: run `secretary-ops fixture-check`.
- **A real Google Sheet.** Sheet code runs against an in-memory double that models how Sheets stores values (dates as serial numbers, forced text, formulas). `secretary-ops sheet-test` is the first real write.

## Known limits

- **Hand edits and offline changes.** If the owner edits a row by hand while the same task has a change waiting in the queue (Google was down), the queued row overwrites his edit when it is sent.
- **Rows deleted by hand come back** the next time that task changes. To remove a task, ask the assistant to drop it.
- **Reminders before timed tasks (S14) and message drafts (S15)** are not built. The idea brainstorm (S16, S17) is written but switched off.
- **Scheduled messages can name a target chat.** The scheduler tool lets the agent set where a job's message goes. That scheduled messages reach only the owner rests on the persona rules and on Telegram refusing chats that never started the bot, not on configuration.
- **Web access is off.** In Hermes a subagent can only use tools its parent has, so "web for the research subagent only" cannot be enforced by config. See `skills-p1/README.md`.
- **A report for a finished period is frozen at first computation.** Attendance marked in YCLIENTS afterwards does not change it; `secretary-ops fixture-check` recomputes a month.
- **Python dependencies are not pinned to exact versions** in the image build (`mcp>=1.2,<2`, `gspread>=6`, ...).

## Requirement coverage (P0)

| PRD | Where | Test |
|---|---|---|
| S1 allow-list, voice + text | Hermes gateway (`TELEGRAM_ALLOWED_USERS`; unknown users are ignored when an allow-list is set), `transcribe.sh` | `test_transcribe_sh.py`; allow-list manual (SETUP §11) |
| S2–S7 capture, statuses, updates, owed items | `tasks/store.py`, `skills/secretary-capture` | `test_tasks.py` |
| S8 glossary | `glossary.py`, `stt/glossary_fix.py` | `test_glossary_mcp.py` |
| S9–S13 schedules, morning, evening, roll-over, weekly | `skills/*`, `scripts/create_cron.sh`, `TaskStore.day_plan/day_summary/week_digest` | `test_tasks.py` |
| Y1–Y3 one read-only tool, totals only | `yclients/server.py`, `LiveSource` (GET-only path allow-list, field allow-list) | `test_reports.py` |
| Y5–Y7 monthly in the owner's layout, periods, weekly vs previous | `yclients/reports.py`, `format_monthly` | `test_reports.py` |
| Y11 stored locally, same numbers twice, sheet copy | `ReportEngine._run/_settle/_mirror` | `test_closed_month_is_frozen_and_copied_once`, `test_day_row_is_written_once_the_day_is_over` |
| Y12 unavailable means no numbers | `ReportEngine._run`, strict adapter | `test_unreachable_shows_no_numbers`, `test_a_wrong_field_name_never_becomes_a_report` |
| Sheet rules (tabs, ID lookup, re-read, append-only, retry, `_meta`) | `sheets.py`, `TaskStore.flush_outbox/sync` | `test_tasks.py` |
| Acceptance 3 every task touched today | `TaskStore.day_summary` (`moved_today`) | `test_evening_summary_shows_every_task_touched_today` |
| Acceptance 5 fixture | `metrics.compare_to_fixture`, `secretary-ops fixture-check` | comparator tested; real run needs YCLIENTS access |
| Acceptance 6 / 7 | `secretary-ops pii-scan`, `secretary-ops finance-refused` | adapter PII tests; `test_ops.py`; real run at switch-over |
