---
name: molva-geo-project
description: Client molva-geo (molvageo.ru) — where its knowledge lives in the station and the key facts to keep in mind
metadata:
  type: project
---

Project knowledge lives in the station library C:\Projects\ProjectVault\projects\molva-geo. It holds README.md, rules.md, journal.md, notes/server.md and notes/decisions.md. Read those first; this memory only points there and keeps the essentials.

- Code is in C:\Projects\molva_geo; the repo is private, github.com/NavaTOR314/molva. Nothing of ours goes into the repo, only code and README.
- Deploy is `vault check` and then `vault do deploy`. `vault do prod-check` compares prod with the deployed commit. Never deploy content/: it is edited on prod via the admin.
- Hosting is Timeweb SPb and blocks api.telegram.org. Lead notifications therefore go by email (SMTP Yandex 360, info@).
- Open items are in journal.md under «Дальше»: async email, a DB backup, the www http bug, a Telegram token revoke, and the admin password in the prod config comment.
- Talk to the user in Russian.

**Why:** the user wants all AI-work materials kept out of client repos and inside the station.
**How to apply:** write new findings into the station library, not this memory, and end the work with `vault note`.
