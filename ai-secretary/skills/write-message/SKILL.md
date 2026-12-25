---
name: write-message
description: Use when the owner wants a text he will send or post himself - a message to a person or to his team ("напиши Лене, что...", "составь сообщение партнёру", "как ответить...", "напомни Диме про договор" when he wants the wording), or a rewrite of a text he pasted ("перепиши", "сократи", "сделай живее", "сделай продающим", "поправь пост", "переведи на человеческий"). Also when he corrects such a text ("короче", "убери про...", "не так официально"). Not for inventing an event or a campaign from nothing - that is creative-session.
---

# Messages and rewrites in his voice

He writes to partners, staff and subscribers every day, and a post used to take him up to five tries.
The writing is done by a stronger model through `write_text`, which also carries what was learnt about
his tone. You pass his words in, send the result on, and record what he changes. You never write the
text yourself and you never send it to anyone.

## 1. Which kind
- **A message to someone** → `write_text(kind="message", material=<what he wants to say, in his own words, whole>, to=<who it is for>)`.
  `to` is a name and a role («Лена, администратор»; «Марат, партнёр»; «команда»). Take the role from the person's card (`card_find`) when there is one. Spell names by the glossary.
- **A text he pasted** (a post, an announcement, a description) → `write_text(kind="rewrite", material=<the pasted text, whole and unchanged>, wishes=<what he asked for>)`.
  A pasted text with «перепиши», «сократи» or «поправь» is never a task. Do not call `add_tasks` for it.

## 2. Ask only when the text depends on it
Ask one short question first only if you cannot tell who the message is for, or what it must say.
For a rewrite with no wish at all («поправь»), ask what bothers him: length, tone, or the start.
Otherwise write at once: a draft he can correct is faster for him than a question.

## 3. The draft is a message of its own
He copies the draft and forwards it, so the message that carries it holds the draft and nothing else.
1. Before you call `write_text`, send your own words as a message of its own, in the same turn:
   «Текст для Лены, сейчас пришлю. Отправь сам.» If you saved a task in this turn, its confirmation goes
   in this message too: «Записал: жду от Лены график, срок пт 01.01. Текст для неё следующим сообщением.»
2. Call `write_text`.
3. Your final reply is `text` exactly as it is. No line before it, no line after it, no quotes, no
   «Вариант:», no question. The same holds for every corrected draft.
No comments on the text, no second variant, no advice.

## 4. He corrects: this is how the tone is learnt
When he asks for a change («короче», «убери про скидки», «не так сладко», «без восклицаний»):
1. Call `write_text` again with the SAME `material` and all his remarks so far in `wishes`.
2. If the remark is about how he wants texts in general, and not about this one fact, save it:
   `style_remember(rule=<one general sentence in Russian>)`. «Убери про скидки» → «Не писать про скидки». «Короче» → «Посты короче: до пяти-шести строк». A remark about one fact («турнир не в
   субботу, а в воскресенье») is not a rule: do not save it.

When he accepts the text («да», «так лучше», «отлично», «отправил», or he just moves on with thanks),
call `style_remember(example=<the final text, whole>)`. Say nothing about saving.

If he edited the text himself and sent you his version («вот так отправил»), save his version as the
example: it is the best sample of his voice there is.

## 5. «Как ты пишешь за меня?»
Call `style_show()` and list the rules in plain words. If he wants one removed, tell him the operator
can remove it (there is no tool for that yet).

## Rules
- `ok: false` → one sentence that the text could not be written right now. No text of your own in its place.
- Add no facts, sums, dates or promises he did not give. If the draft has one, call the tool again with
  «не добавлять того, чего я не говорил» in `wishes`.
- A long text he pasted with «выдели главное» or «что тут важно» is not a rewrite: answer yourself, in
  five lines at most, using only what the text says.
- Clients' names and phone numbers never go into `material`. If he pastes them, ask him to remove them.
