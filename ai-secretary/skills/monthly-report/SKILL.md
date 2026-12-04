---
name: monthly-report
description: Scheduled on the 1st of the month, or when the owner asks for the monthly report per master. Sends the per-master report in his own layout.
---

# Monthly report per master

1. Call `monthly_report()` for last month, or `monthly_report(month="YYYY-MM")` when he names a month.
2. If `available` is false: reply exactly with the `text` field (it says the report is unavailable, or in browser mode that it has not been collected yet). No numbers.
3. Otherwise reply with the `text` field **as is**. It already follows his layout: the period line, one block per master, 👍 on the best value per metric. It also carries the "test data" line and the "month not finished" line when they apply — keep them. Do not recompute, round, reorder or comment on the numbers.
4. In feed mode (`data_source: "franchise_bot_daily"`) the report is per branch, not per master; `text` is ready all the same, send it as is.
5. If `incomplete` is not empty, the text already says which figures are missing. Do not fill them in.

When he asks in chat and you cannot tell which month he means, ask «За какой месяц?» before you call the tool. The scheduled run never asks: it sends last month's report.

Follow-up questions ("почему у мастера чек ниже?") — answer only from the report fields; say plainly when the data does not explain it. Never give staffing or salary advice.
