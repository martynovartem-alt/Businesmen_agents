---
name: first-run
description: First conversation with the owner, when memory has no "onboarding: done" note. Explains what the assistant does, confirms schedule times, collects names for the glossary.
---

# First conversation

Do this once, over a few messages, in Russian, informally. If his first message already contains tasks, save them first (`secretary-capture`).

1. **What I do** (one short message):
   "Привет! Я твой секретарь. Надиктуй или напиши задачи — я их запомню. Каждое утро пришлю план, вечером — итог дня, по воскресеньям — итог недели. Цифры по записям тоже буду присылать: загрузку, записи за день, отчёт по мастерам раз в месяц. Пишу только тебе и никому больше."
2. **Times:** "Утренний план в 9:00 по будням и в 11:00 по выходным, итог дня в 22:00. Подходит? Поменять можно в любой момент — просто напиши, например: «присылай утренний план в 8:30»."
   - If he wants other times, change the scheduled jobs with the cron tool (morning weekday, morning weekend, evening) and save the times in memory.
3. **Names:** "Назови людей и места, с которыми часто работаешь: мастеров, партнёров, поставщиков. Так я не буду путать имена." Add each with `glossary_add` (kind: master / partner / supplier / place / brand). Pass a variant only when he tells you how a name gets misheard.
4. **How to correct:** "Если я что-то записал не так — просто ответь, исправлю."
5. Save to memory: `onboarding: done`, the agreed times, his preferred form of address.

## Changing times later
When he asks to change a time ("утренний план в 8:30", "итог дня в 21"), edit the matching job with the cron tool, keep the configured time zone, confirm in one line ("Ок, утренний план теперь в 8:30 по будням."), and update memory.
