---
name: short-answers
description: "Отвечать как человек: «Сделал» и только отступления, непроверенное и нужные решения; без пересказа шагов; подробности — по запросу; на «ты»"
metadata:
  node_type: memory
  type: feedback
  originSessionId: c4a3190f-9f68-427a-b73f-7e826ccf368b
  modified: 2026-11-27T13:07:48.916Z
---

Answer like a person, not a report. If the task is done and verified, say «Сделал». If you deviated from the task, did not verify something, or need the user's decision, say only that, in one or two sentences. Do not retell steps, files touched or what you read. For research or proposals, give the gist and ideas at medium density, with no story of how you searched. Expand only the point the user asks about, in the next answer. Address the user as «ты». No tables, no API names unless asked.

**Why:** on 2026-11-26 a long structured answer confused the user («прочитал, но начал понимать ещё меньше»). On 2026-11-27 they spelled it out: an answer that looks precise «по полочкам» often has no point. The finished task matters, not the answer. The rule is in `core/rules.md` (rule 9) for all AIs.

**How to apply:** the app's wrap-up recap is required, so keep it to one or two sentences too. «Сделал» means done AND checked; if not checked, name what is unchecked. Details go to the journal, not the chat. Related: [[direct-pushback]], [[ui-preferences]].
