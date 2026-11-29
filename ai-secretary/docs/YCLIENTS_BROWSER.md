# YCLIENTS without the API: browser mode

Use this while the YCLIENTS API is not available for the client's account. The numbers are read from
YCLIENTS' own report screens by a separate program, the **collector**, and handed to the secretary
as small files of totals. Switch to `live` when API access arrives (last section).

```
collector (a Mac with a real, logged-in browser)        the secretary (VM, Docker)
  reads «Основные показатели», «Отчёты», «Записи»   →     data/local/yclients_import/
  writes weekly-YYYY-MM-DD.json, monthly-YYYY-MM.json     booking_reports tools check, store and
  copies them into the VM                                 format them → Telegram and the sheet
```

The secretary itself has no browser, no shell and no YCLIENTS password. That does not change.

## What the owner gets in this mode

| Report | Browser mode |
|---|---|
| Monday weekly block in the morning plan | Yes, per location, against the week before |
| Monthly report per master (1st of the month) | Yes, in YCLIENTS' own definitions |
| The same two reports on request ("как прошла неделя?") | Yes, for finished periods |
| Today's load in the morning plan | No. The line is left out |
| Today's bookings in the evening summary | No. The line is left out |
| Weekly fill rate per master, online/admin split | No |
| Revenue, cash, payroll | Never, in any mode |

A report exists only after its period has ended and its file has arrived. Until then the owner is
told in one sentence that it has not been collected yet, with no numbers.

## The data boundary

- **The login stays with the collector.** The YCLIENTS session and password never enter the VM or
  this repository.
- **The collector's login is wider than the API's.** The API uses a system user limited to bookings
  and clients. A browser session is a full staff login and can see finance screens. The boundary is
  therefore what the collector writes into the files, not what the login can see. Tell the client this
  before turning the mode on.
- **Allow-list.** The secretary accepts only the keys in the tables below. A file with any other key
  is refused as a whole, and a key that looks like money (`revenue`, `выручка`, `salary`...) is
  refused with a message saying so. Average check is the only money figure.
- **No client data.** The only free text is a master's name. Text that looks like a phone number,
  an e-mail address or a link is refused.
- **Fail closed.** A missing or wrong-typed value makes the report unavailable. Nothing is guessed.

## File format

One file per finished week and one per finished month, UTF-8 JSON, at most 256 KB.
Examples with made-up numbers: [`config/yclients_import.example/`](../config/yclients_import.example/).

**`weekly-<Monday>.json`**, for example `weekly-2026-01-05.json`

| Key | Required | Meaning |
|---|---|---|
| `schema` | yes | `1` |
| `kind` | yes | `"weekly"` |
| `week_start` | yes | The Monday, `YYYY-MM-DD`; must match the file name |
| `collected_at` | yes | `YYYY-MM-DD HH:MM`; a newer value replaces the stored report |
| `branches[].company_id` | yes | Must be one of `yclients.companies` in `client.yaml` |
| `branches[].current` | yes | Totals for the week (keys below) |
| `branches[].previous` | yes | The same keys for the week before, or `null` for the first week |
| `branches[].no_shows_by_master` | no | `{"master name": count}` |

Totals: `fill_rate` (percent, may be `null`), `visits`, `new_clients`, `no_shows` are required;
`cancelled`, `bookings`, `average_check` are optional.

**`monthly-<YYYY-MM>.json`**, for example `monthly-2026-01.json`

| Key | Required | Meaning |
|---|---|---|
| `schema`, `kind`, `collected_at` | yes | As above, `kind` is `"monthly"` |
| `month` | yes | `YYYY-MM`; must match the file name |
| `branches[].company_id` | yes | As above |
| `branches[].masters[]` | yes | At least one master (keys below) |
| `branches[].salon_fill_rate` | no | YCLIENTS' average for the branch |
| `branches[].skipped` | no | Names left out (administrators, masters with no visits) |

Per master: `master`, `fill_rate`, `average_check` (may be `null`), `visits`, `return_rate`,
`new_clients`, `addons` (a count, not money) are required; `returned`, `return_base`, `clients` are optional.

The metric definitions the collector must follow are in
[`skills/yclients-reports/SKILL.md`](../skills/yclients-reports/SKILL.md), section "What the numbers mean".
One trap: YCLIENTS' «Отменённых» figure on «Основные показатели» includes no-shows. Take `no_shows`
and `cancelled` from «Обзор → Записи» by visit status.

## Connect a collector

The collector is any program that can read the report screens in a logged-in browser. It is not
part of this repository, because it holds the session and is tied to one machine.

**1. Add the writer to the collector.** [`collector/secretary_export.py`](../collector/secretary_export.py)
is one file with no dependencies. It writes both formats, leaves out every key that is not on the
list (revenue included) and never leaves a half-written file.

```bash
# copy the writer next to the collector's own code
mac$ cp ~/Desktop/Work_Home/repo-push/ai-secretary/collector/secretary_export.py ~/yclients_reports/
```

In the collector, after a weekly or a monthly run has its numbers:

```python
from secretary_export import write_weekly, write_monthly

path, left_out = write_weekly("out", week_start, branches)    # week_start is the Monday
path, left_out = write_monthly("out", "2026-01", branches)
```

The shape of `branches` is shown at the top of `secretary_export.py`.

**2. Copy the file into the VM.** While the VM runs on the same Mac:

```bash
# find the full path of multipass once; scheduled jobs often run without your PATH
mac$ which multipass
# copy every collected file into the secretary's import folder
mac$ multipass transfer out/*.json secretary:/home/ubuntu/Businesmen_agents/ai-secretary/data/local/yclients_import/
```

After the move to the client's server, use `scp` or `rsync` to the same folder there.

**3. Schedule it before the secretary's own messages.** The morning plan runs at 09:00 and the
monthly report at 09:05 on the 1st (Moscow time). Collecting the week on Monday at 01:00 and the
month on the 1st at 01:20 leaves time to notice a failure.

## Turn it on (VM)

```bash
# go to the project folder
vm$ cd ~/Businesmen_agents/ai-secretary
# add the branch IDs and the names to show:  yclients.companies: {<branch id>: "<location name>"}
vm$ nano data/local/client.yaml
# set YCLIENTS_MODE=browser (the two tokens can stay empty)
vm$ nano .env
# recreate the container so it reads the new .env
vm$ docker compose up -d
# check every file in the import folder; prints totals only, exits with an error if a file is refused
vm$ docker compose exec secretary secretary-ops import-check
```

Then ask the bot «сводка за прошлую неделю» and «отчёт по мастерам за прошлый месяц».
Before showing it to the client, compare one week and one month with the same screens in YCLIENTS.

## Day to day

- **A file did not arrive.** The owner gets "ещё не собран(а)" and no numbers. Fix the collector,
  copy the file in, and the next request serves it. Nothing needs restarting.
- **A period was collected again.** A file with a newer `collected_at` replaces the stored report.
  The sheet row written the first time is not rewritten; correct it by hand if it matters.
- **The YCLIENTS session expired.** That is the collector's problem and is solved on its machine.
  The secretary only sees a missing file.
- **A file is refused.** `import-check` names the file and the key. The usual causes are a money key,
  a branch ID that is not in `client.yaml`, or a file name that does not match the period inside.
- **Old files.** Once a report is stored, its file is no longer needed and can be removed.

## When the API becomes available

1. Get the tokens (the message for the client is in the PRD, "First launch").
2. In `.env` set `YCLIENTS_MODE=live` and both tokens, then `docker compose up -d`.
3. Run `secretary-ops yclients-check`, `finance-refused` and `fixture-check` as in
   [SETUP_VM.md](SETUP_VM.md), section 13. `fixture-check` matters here: the API figures are computed
   by the secretary, the browser figures are YCLIENTS' own, and the two can differ by definition.
4. Stop the collector's copy step. Today's load and today's bookings come back with this switch.
