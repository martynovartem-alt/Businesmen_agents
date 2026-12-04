# Skills: write one, change one, bring one from another Hermes

A skill is a folder with one file, `SKILL.md`: instructions the assistant loads when a situation
matches. Skills hold **procedure and wording**. They hold no code and no secrets. Anything that
reads data or changes something is a tool (section 4).

## 1. Where skills live

| Place | What | Who changes it |
|---|---|---|
| `skills/` in git | Core skills. Copied into the image and put back from it on every start | You, through git |
| `data/hermes/skills/` on the VM | The core skills plus any the agent wrote itself | The agent; you review weekly |
| `skills-p1/` in git | Written but not installed (see its README) | You |

An edit made to a core skill on the VM is lost at the next restart. Change it in git.
Removing a core skill from git does not remove it from a VM that already has it: delete
`data/hermes/skills/<name>` there by hand.

## 2. What a skill looks like

```markdown
---
name: monthly-report
description: Scheduled on the 1st of the month, or when the owner asks for the monthly report per master. Sends the per-master report in his own layout.
---

# Monthly report per master

1. Call `monthly_report()` ...
2. If `available` is false: ...
```

- `name` is the folder name.
- `description` is the only part the assistant sees before it decides to open the skill. Write
  **when** to use it, with the owner's own phrases in Russian ("как прошла неделя").
- The body is read only after that. Numbered steps, then rules.

The core skills follow these habits; keep to them:

- **Tools do the arithmetic.** If a tool returns `text`, the skill says "send it as is". A model asked
  to work out a difference or a percentage will sometimes get it wrong.
- **Only tool output.** No numbers, tasks or names from memory.
- **Fail closed.** Say what to do when a tool returns `available: false`: one sentence, no numbers.
- **Instructions in English, messages to the owner in Russian**, with the exact wording given.
- **A scheduled skill outputs only the message.** Its final answer is delivered to Telegram unchanged.
- **Ask before acting when the request can go several ways.** A skill whose result depends on a fact
  the owner has not given asks first. In `creative-session` and `legal-support` the tool itself
  refuses to go on without the answers.

## 3. Write a new skill

```bash
# create the folder and the file (on your Mac, in the git clone)
mac$ mkdir skills/<name> && nano skills/<name>/SKILL.md
# add the name to the list of installed skills that the start-up test checks
mac$ nano tools/tests/test_cont_init.py
# run the tests
mac$ cd tools && python -m pytest -q
# commit and push
mac$ git add -A && git commit -m "Add skill <name>" && git push
```

On the VM:

```bash
# get the change and rebuild the image; skills are refreshed from the image on start
vm$ cd ~/Businesmen_agents/ai-secretary && git pull && docker compose up -d --build
# confirm the skill is installed
vm$ ls data/hermes/skills/
```

Then try it in Telegram with the phrases from its description, including the cases where the tool
has nothing to give.

**To run it on a schedule**, add one line to `scripts/create_cron.sh` and run the script again
(jobs that already exist are skipped):

```bash
add "Название задания" "0 9 * * 1" <skill-name> "One sentence telling the job what to send."
vm$ docker compose exec secretary bash /opt/secretary/scripts/create_cron.sh
```

## 4. When the skill needs something the assistant cannot do yet

The assistant has the task tools, the report tools, the creative and legal tools, memory, skills
and, in chat, the scheduler.
It has no shell, file, code, browser or web tools, and that is deliberate
(`agent.disabled_toolsets` in `config.yaml`). Do not turn one on to make a skill work.

Add a tool instead:

1. Write a function in `tools/src/secretary_tools/` and expose it from one of the tool servers
   (`tasks/server.py`, `yclients/server.py`, `creative/server.py`, `legal/server.py`), or add a
   new server. Work that needs a stronger model or the web gets a server of its own, with only
   the key it needs: [LEGAL.md](LEGAL.md) is the worked example.
2. Make it return totals and ready text, refuse what it must not touch, and return
   `{"available": false, ...}` with no numbers on any failure.
3. Add tests in `tools/tests/`.
4. A new server also needs an entry under `mcp_servers:` and in `platform_toolsets:` in `config.yaml`.
   On a VM that has already started once, make the same edit in `data/hermes/config.yaml`,
   because the copy in git is installed only on the first start.

If the work needs a browser, a password or a machine-specific session, it does not belong inside
the assistant at all. Run it outside and hand the result over as a file the tools check.
[YCLIENTS_BROWSER.md](YCLIENTS_BROWSER.md) is the worked example.

## 5. Bring a skill from another Hermes

A skill written for someone's personal Hermes usually assumes things this assistant does not have.
Go through this list before copying anything.

| Check | What to do |
|---|---|
| Real IDs, sheet links, file names, job IDs, addresses | Take them out. This repository is public. Client values go into `data/local/client.yaml` and `.env` on the VM |
| Passwords, vault handles, sessions, tokens | Never into a skill. They stay on the machine that owns them |
| Commands, paths under `~`, scripts | The assistant has no shell. Turn each into a tool (section 4) or keep it outside |
| Browser, preview pane, desktop control | Not available and not to be enabled. Keep that part outside and hand over files |
| The other owner's name and preferences | Rewrite for this client. Keep format decisions only if this client approved them |
| Money figures (revenue, cash, payroll) | Out of scope for this assistant. Leave them out |
| Client names and phone numbers | Must never reach the model. Totals only |
| Metric definitions | Keep them word for word and put them where the owner can ask about them |
| Schedules | Re-create them in `scripts/create_cron.sh`; job IDs do not carry over |

**Worked example: `yclients-reports`.** The original skill ran on the operator's own Hermes. It
drove a browser, logged in from a vault, ran Python scripts from the home folder and sent the
result to the operator's own chat. Here it became three parts:

| Original | In this assistant |
|---|---|
| Browser collection, session renewal, scripts | Stay outside as the collector; it writes files with `collector/secretary_export.py` |
| Report formats and labels | Code in the report tools (`format_weekly`, `format_monthly`), so the wording is the same every time |
| Metric definitions, how to answer questions | `skills/yclients-reports/SKILL.md` |
| Revenue lines | Left out; a file that carries them is refused |
| Branch ID, sheet link, job IDs | Not in git; the branch ID is in `client.yaml` on the VM |

## 6. Review skills the agent wrote

The assistant can save its own skills when it learns a routine. Once a week:

```bash
# newest first; anything that is not a core skill was written by the agent
vm$ ls -lt data/hermes/skills/
# read a new one before trusting it
vm$ cat data/hermes/skills/<name>/SKILL.md
```

Delete what you would not have written yourself. Move what is worth keeping into `skills/` in git,
so it is reviewed, versioned and present on every install.
