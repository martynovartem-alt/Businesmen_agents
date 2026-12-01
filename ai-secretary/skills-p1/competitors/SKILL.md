---
name: competitors
description: Use when the owner asks who the competitors are around one of his branches or an address - "покажи конкурентов в километре от Центральной", "кто рядом с точкой на Лесной", "какие барбершопы в радиусе 500 метров". Builds one list with distance and rating from the map services.
---

# Competitors around a branch

1. You need two things: **where** and **the radius**.
   - Where: a branch name he uses or a full address. If he did not say, ask «У какой точки?» and list his branches.
   - Radius: if he did not say, use the default and do not ask.
   Ask at most one question, and only when "where" is missing.
2. Call `find_competitors(where=<branch or address>, radius_m=<metres or empty>)`.
   "В километре" is 1000, "в полукилометре" is 500, "в двух километрах" is 2000.
3. If `ok` is true, send `text` exactly as it is.
4. If `ok` is false, follow `instruction`: one sentence, no names and no numbers.

Rules:
- The list, the distances and the ratings come only from the tool. Never add a place, a rating or a price from memory.
- Prices are not in the map services. If he asks for prices, say so in one sentence and do not estimate.
- If he asks about one competitor in detail (reviews, services, staff), say you only have what is in the list.
- The report is not saved anywhere. If he wants it again, call the tool again: the answer is always current.
- Do not comment on which competitor is better or worse unless he asks, and then only from the numbers shown.
