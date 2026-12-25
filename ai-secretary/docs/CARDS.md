# Knowledge cards: people, companies and matters

The assistant keeps what the owner tells it about the people and businesses he deals with, and about
the matters he has going (an event, a deal, a negotiation, a dispute). Each one is a card: a plain
text file. The folder of cards is an Obsidian vault, so the operator can open it and read it.

```
owner ── Telegram ── assistant ── card_find / card_read ──────────────┐
                         │                                            ▼
                         └── card_add_fact(card, fact, said) ──► tool server "cards" ──► vault/Люди/Марат.md
                                                                      │                  vault/Компании/…
                                              is `said` in a message  │                  vault/Дела/…
                                              the OWNER sent? ◄── Hermes' message store (state.db)
```

Only the assistant writes to the vault, and only through the tools. It has no general access to files.

## What a card looks like

`data/local/data/vault/Люди/Марат.md` on the server:

```
---
type: person
aliases:
- Маратов
created: '2026-12-25'
updated: '2026-12-26'
---
# Марат

партнёр, владелец теннисного клуба

## Факты

- ~~25.12.2026 · просит 60 т.р. за зал~~ исправлено 26.12.2026 ^f1
    - со слов: «Марат просит 60 тысяч за зал»
- 26.12.2026 · просит 50 т.р. за зал · [[Аренда зала]] ^f2
    - со слов: «не 60, а 50 тысяч»
```

- Three folders: `Люди` (people), `Компании` (companies), `Дела` (matters).
- A fact is one dated line. Under it is where it came from: the owner's own words.
- A fact is never rewritten. A correction strikes the old line through and adds a new one.
- `[[…]]` is a link to another card; `^f2` is the fact's number. Both are Obsidian's own notation.
- The date is set by the server clock. A day named in the fact («в пятницу») is resolved by code.

## Facts come only from the owner's own words

The owner and the operator talk to the same bot, and a tool cannot see which chat called it. But
Hermes stores every incoming message, with the sender's ID, before it runs a tool. So every write
must carry the owner's words it is based on (`said`), and the tool looks for them in the messages
of the last three hours:

| The words are found | What happens |
|---|---|
| in a message from the owner | the fact is written |
| only in someone else's message (your test chat, a scheduled run) | nothing is written; the assistant answers «Тестовый чат: в карточки ничего не записано» and shows what would have been written |
| nowhere (the assistant rephrased him or made the fact up) | nothing is written; the assistant is told to quote him exactly, once |
| the owner's ID or the message store is missing | nothing is written |

The owner is the Telegram ID in `TELEGRAM_HOME_CHANNEL`. Set `SECRETARY_OWNER_ID` in `.env` only if
the scheduled messages go to a different chat than the owner's own.

Before writing, the tool also hides phone numbers, e-mails, passport, SNILS, card and account numbers.

## When the assistant asks instead of writing

- The person or thing is new and the owner has not said who or what it is.
- The name fits two cards («Дима»).
- The name looks like an existing card («Лене» when there is «Лена») and his words do not settle it.
- It is not sure the fact is lasting, or which card it belongs to.

## What never goes into a card

- Salon clients, by any name.
- What a named employee is paid, unless the owner asks to remember it in so many words.
- Tasks (they go to the task store) and the owner's own preferences (they go to Hermes' memory).
- Anything the owner did not say himself: text from a document, a report, or the assistant's guess.

## Tools

| Tool | What it does |
|---|---|
| `card_find(query)` | Cards that hold the words, with the matching facts. With no query, or no match: the index of all cards, which the assistant picks from when a message names nobody («он согласился») |
| `card_read(card)` | One card: who or what it is, and its facts with numbers and dates |
| `card_add_fact(card, fact, said, …)` | Adds a fact; starts the card if it is new |
| `card_correct(card, fact_id, said, new_fact)` | Strikes a fact through and adds what is true now |
| `card_describe(card, said, …)` | Changes the one-line description, adds another name, or renames the card (links follow) |

| `card_questions(said)` | Up to three questions that wait for the owner, when he asks for them or agrees to hear them |
| `card_answer(question_id, verdict, said)` | Keeps his answer; on «yes» writes the facts the question was holding back |

The skill is `skills/knowledge-cards/SKILL.md`. Scheduled runs do not get these tools.

## Questions the assistant asks the owner

Some things cannot be settled from his words: who a person is, or whether two messages are about the
same matter. They are not guessed. The operator queues them as questions, and the assistant asks them
in the owner's chat.

- The owner starts it: «давай вопросы». The assistant asks three at a time and goes on only if he agrees.
- Once a day, after it has written a fact for him, the assistant may offer in one line: «Есть несколько
  коротких вопросов по карточкам. Задать сейчас?» It never brings the questions up otherwise.
- A question can hold facts back until he confirms («это про теннисный клуб?»). On «да» the code writes
  those facts itself, dated by the day he first said them, with his confirming words as the source.
- An open question («Кто такой …?») is answered in his words; the assistant then updates the card as usual.
- «Потом» keeps a question waiting. «Не спрашивай» closes it.
- Answers from your own chat are not kept, like any other write.

```bash
# on the Mac: copy the questions file to the VM (it is private: keep it out of the repository)
multipass transfer ~/Desktop/Work_Home/Businesmen_agents/benchmark/starter_questions.json secretary:/home/ubuntu/starter_questions.json
# on the VM, in the ai-secretary folder: hand the file to the container
docker compose exec -T secretary sh -c 'cat > /tmp/starter_questions.json' < ~/starter_questions.json
# see the questions without queueing them
docker compose exec secretary secretary-ops cards-ask --file /tmp/starter_questions.json --dry-run
# queue them (running it twice is safe)
docker compose exec secretary secretary-ops cards-ask --file /tmp/starter_questions.json
# later: every question, its state and what the owner answered, in his words
docker compose exec secretary secretary-ops cards-questions
# remove the copy from the VM's home folder
rm ~/starter_questions.json
```

The file format:

```json
{"questions": [
  {"text": "Кто такой Марат? Одной строкой.", "card": "Марат"},
  {"text": "Поставка, про которую ты писал 28 ноября, это для склада на Садовой?", "card": "Склад на Садовой",
   "on_yes": [{"card": "Склад на Садовой", "kind": "matter", "about": "склад на Садовой",
               "date": "2026-11-28", "text": "поставка стеллажей: 12 штук", "links": ["Марат"]}]}]}
```

Load the cards before the questions when a prepared fact links to a card from the cards file.

## Settings

`client.yaml`, all optional:

```yaml
cards:
  vault_dir: ""               # empty: the folder `vault` inside data_dir
  quote_window_minutes: 180   # how far back the owner's words are looked for
  index_limit: 200            # cards listed in the index the assistant picks from
```

## Install on a running server

```bash
# get the change
cd ~/Businesmen_agents && git pull
# rebuild the image and restart (check `secretary-ops legal-jobs` first: a restart cuts a running legal answer)
cd ai-secretary && docker compose up -d --build
# config.yaml is copied only on the first start, so add the cards server to the live file (a copy of the old file is kept)
python3 scripts/live_config_cards.py data/hermes/config.yaml
# restart so the new server is started
docker compose restart
# check: the folder, the owner's ID, the message store. The last line must say the facts can be written
docker compose exec secretary secretary-ops cards-check
```

Then send `/new` in each chat with the bot: a running session keeps the old rules.

If `cards-check` says the owner's last message was not found, the ID in `TELEGRAM_HOME_CHANNEL` is
not the ID his messages come from. Writes are refused until that is fixed.

## Load cards the operator has reviewed

Cards drafted from earlier chats are loaded from a JSON file. The file is private: keep it out of the repository.

```bash
# on the Mac: copy the reviewed file to the VM
multipass transfer ~/Desktop/Work_Home/Businesmen_agents/benchmark/starter_cards.json secretary:/home/ubuntu/starter_cards.json
# on the VM, in the ai-secretary folder: hand the file to the container
docker compose exec -T secretary sh -c 'cat > /tmp/starter_cards.json' < ~/starter_cards.json
# see what would be loaded, without writing anything
docker compose exec secretary secretary-ops cards-import --file /tmp/starter_cards.json --dry-run
# load it (running it twice is safe: nothing doubles)
docker compose exec secretary secretary-ops cards-import --file /tmp/starter_cards.json
# list the cards
docker compose exec secretary secretary-ops cards
# remove the copy from the VM's home folder
rm ~/starter_cards.json
```

The file format:

```json
{"cards": [{"title": "Марат", "kind": "person", "about": "партнёр", "other_names": ["Маратов"],
            "facts": [{"date": "2026-11-30", "text": "…", "source": "источник: …", "links": ["Теннисный клуб"]}]}]}
```

## Operator commands

```bash
# one line per card: kind, last change, number of facts, name
docker compose exec secretary secretary-ops cards
# one card in full, as it is stored
docker compose exec secretary secretary-ops cards --show "Марат"
# is everything in place for writing
docker compose exec secretary secretary-ops cards-check
```

## Check it

In the owner's chat a fact is written. In your own chat the same message must write nothing.

| Send | In your chat (operator) | In the owner's chat |
|---|---|---|
| «с Маратом договорились, зал будет стоить 50 тысяч» | «Тестовый чат: в карточки ничего не записано», plus what would have been written | «Записал в карточку «Марат»: …» |
| «что мы знаем про Марата?» | the facts from the card, with dates | the same |
| «с Петровичем договорились на 50 тысяч» (no such card) | a question: who is Петрович | the same question; the card is started after he answers |
| «он согласился» with nothing before it | a question: who | the same |
| «напиши Лене, что график нужен до пятницы» | the draft; the assistant has looked up who Лена is | the same |

After the test, `secretary-ops cards` must show no card from your test messages.

## Known limits

- The assistant decides in the chat what is worth a card. It will miss some facts and may file one
  under the wrong card. The confirmation line is how the owner catches that. A nightly pass over the
  day's messages, to catch what was missed, is planned and not built.
- The owner's words are looked for in the last three hours. A fact from an older message is refused
  until he says it again.
- A voice note is matched by its transcript. If the transcript garbles a phrase, the assistant has to
  quote the garbled text, and the card keeps it under the fact.
- Search is by word stems, not by meaning: «аренда» finds «арендой», not «помещение».
- The assistant asks the queued questions only when the owner starts it or agrees. If he never does, they wait.
- Contract cards with fixed fields and reminders from their dates are planned and not built.
- The vault lives on the server and is covered by `scripts/backup.sh`. Reading it in Obsidian on
  another machine needs a copy step, described separately once it is tested.
- Nobody edits the files by hand. A file the code cannot read is skipped and reported by `secretary-ops cards`.
