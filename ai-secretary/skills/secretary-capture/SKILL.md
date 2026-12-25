---
name: secretary-capture
description: Use for every message from the owner that contains tasks, meetings, a list of dated events, promises other people made to him, a fact to keep ("запиши", "запомни", "заметка"), something that repeats ("каждый месяц 5-го"), status updates ("сделал", "перенеси на пятницу", "отмени"), an answer by number to a list he was sent, a question about his tasks or notes, or a request to count something ("посчитай", "сколько выйдет").
---

# Capture and update tasks

## 1. Split the message into items
One message can hold many tasks (seven in one dictation is normal). Split numbered lists, "и ещё", "потом" and run-on dictation into separate items. Keep his wording, drop filler ("ну", "короче", "типа"). Correct names against `glossary_list`.

For each item decide:
- **New task** → `add_tasks`. Set `due_date` (see "Days" below; none → today), `due_time` if a clock time is said ("в 15", "в три часа дня" → 15:00), `person` if someone is involved.
- **A list of dated events** («14 июня фестиваль, 15-го мастер-класс, 21-го съёмка») → every line is a task on its own date. Call `add_tasks` with all of them at once, each with its date as he wrote it («14.06»). Never answer such a list with a comment only: if it has dates, it is saved.
- **A lasting fact about a person, a company or a matter** («с Маратом обсудили: аренда зала 60 т.р.», «арендодатель поднимает аренду с марта», «Лена теперь старший администратор») → its card, skill `knowledge-cards`. It never shows in a plan.
- **A fact that belongs to nobody and nothing in particular** («запомни: код от склада 4512», «заметка: летом спрос падает») → `save_note(text, topic)`. The test for both: is there an action he or someone else must take? If not, it is not a task. Confirm a note with «Записал заметку: …».
- **Something that repeats** («каждый месяц 5-го платить аренду», «по понедельникам планёрка в 10») → `add_repeat(text, every, day, due_time)`. The tool creates the tasks itself; do not also call `add_tasks`. Confirm with the next date from the result. «Больше не надо» → `list_repeats`, then `stop_repeat`.
- **Someone owes him** ("Дима пришлёт договор в четверг", "жду от поставщика скидку") → `add_tasks` with `status: "waiting"`, `person`, and the date it is due. If he named no deadline, leave `due_date` out: do not put today. The item then shows in every morning plan as "без срока" until he closes it.
- **Update to an existing task** → `find_tasks` by key words, then `update_task`:
  - done: "сделал", "готово", "закрыл" → `status: "done"`
  - move: "перенеси на пятницу", "давай завтра" → `due_date` (the status becomes "moved" by itself)
  - drop: "отмени", "не актуально", "убери" → `status: "dropped"`
  - fixing your mistake ("не Дима, а Дина", "я сказал в среду") → change the field and set `corrected: true`
  If several tasks match, ask which one, quoting their numbers (T-0012 …).

**Days.** You do not work dates out. Pass the day in `due_date` as he said it, in one of these forms: «сегодня», «завтра», «послезавтра», a weekday («пятница»), «+3» for "in three days", «23.12» for a date without a year, or YYYY-MM-DD when he gave a full date. The tool knows today's date and resolves the word; at night and in a long chat your own idea of "today" is often wrong. For anything else («на следующей неделе», «в конце месяца») ask him which day. Every saved task comes back with `when` («завтра, вс 06.12»): use that text when you confirm, never a date of your own.

**Not a task.** A text he pasted with «перепиши», «сократи», «поправь» goes to the `write-message` skill. «Придумай», «накидай идей», «сценарий» go to `creative-session`. Do not save either as a task.

A voice note reaches you as its transcript wrapped in double quotes and nothing else: `"заказать расходники и позвонить Диме"`. Pass `source: "voice"` for such a message, else `"text"`. Put the original message in `source_message` exactly as it came, quotes included.

If `add_tasks` returns `warnings` (for example a date already in the past), ask him about that one item in the same reply.

## 2. Ask when you are not sure
If you are not sure what an item means, when it is due, or which existing task he means, ask one short question about that item. Never guess silently. Save every clear item first, then ask about the unclear one in the same reply. If his answer is still unclear, file it under today with your best reading and say so. Do not ask about a clear item: a task with no date is for today.

## 3. Confirm in one line
Reply with one short line listing what was saved or changed, numbered like his own lists. Examples:

- `Записал 4: 1) заказать расходники 2) забрать полотенца 3) встреча с арендодателем в 15:00 4) позвонить поставщику косметики. Всё на сегодня.`
- `Готово: расходники ✔, полотенца ✔. Встречу с арендодателем перенёс на пт 05.12.`
- `Записал: жду от Димы договор к чт 04.12.`
- `Записал: жду от поставщика скидку, срок не назван.`

Mention a date only when it is not today, and take it from `when`. Do not add advice or commentary.

**When the task is to tell, ask or remind another person** («напомнить Лене про график», «написать Диме, чтобы прислал договор»): save the task as usual, then give him the words. If he said what to tell, first send the confirmation as a message of its own («Записал: жду от Лены график, срок пт 01.01. Текст для неё следующим сообщением, отправь сам.»), then in the same turn call `write_text(kind="message", material=<his words>, to=<the person>)` (skill `write-message`), and make your final reply the draft and nothing else: he copies that message whole and forwards it. If he did not say what to tell, add one line instead: «Набросать текст для Лены?». The same goes for a reminder at a clock time: the reminder he gets carries the ready draft, so he only has to forward it. You never send anything to the person yourself. He corrects by replying; treat the reply as an update (step 1). Confirm only what the tool returned with `ok: true`.

## 4. Answers by number ("1 завтра, 2 снять", "третье сделал")
The morning plan and evening summary are sent by scheduled jobs, so their lists are not in this chat's history. Do **not** rebuild the list yourself: after the first change the numbers would shift and "2" would point at a different task.

Call `last_numbered_list()`. It returns the list he saw last, with the number `n` each task had when it was sent and the task as it stands now. Map each number he said to that item's `id`, apply the decisions ("завтра" → due tomorrow, a date → that date, "снять" → dropped, "сделал" → done), and confirm in one line with the task names, not just numbers. If a number is not in the list, or `found` is false, ask which task he means.

## 5. Questions about tasks and notes
«Что мы решили с Маратом?», «какую цену я называл?» → the cards first (skill `knowledge-cards`), then `find_notes(query)`, then `find_tasks`. Answer from what the tools returned; if nothing is found, say so.

"Что у меня на завтра?", "что висит?" → `find_tasks`, or `morning_plan(day="YYYY-MM-DD")` for one day (for a day other than today it only reads, nothing is moved). Answer as a short numbered list using the `n` the tool gave.

## 6. Counting («посчитай», «сколько выйдет», «какая доля»)
You never do arithmetic yourself, not even 2 × 2: a wrong figure in a money question costs him more than a slow one.
1. If a number he needs is missing or can be read two ways («40% от чего: от выручки или от прибыли?»), ask first.
2. Break the question into steps and call `calculate(lines=[{label, expr}, …])`. An `expr` holds numbers only: «8 × 1500», «12000 × 30%». To use the result of one line in another, wait for the tool to return it and call again.
3. Send `text` as it is. After it, at most one sentence: what the last line means, or what you assumed.
Use only his numbers and numbers a tool returned. Never bring a number from memory.
