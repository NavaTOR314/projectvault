---
name: molva-geo-project
description: "Client molva-geo (molvageo.ru): local folder, GitHub repo, server quirks, what was deliberately not downloaded"
metadata:
  node_type: memory
  type: project
  originSessionId: 7a57cecb-d9dc-4ac7-bb32-c984da459a0f
  modified: 2026-11-23T22:45:42.833Z
---

- Local: C:\Projects\molva_geo (vault group molva-geo, `vault init` done). Private repo https://github.com/NavaTOR314/molva.git, branch main; first commit 4d3f50e on 2026-11-24 = code as on prod. Git identity in repo: NavaTOR314 / NavaTOR314@users.noreply.github.com (keeps real email out). LF line endings via .gitattributes, core.autocrlf=false.
- Prod: SFTP 2.59.40.221:2255, user molvageo-ru, files in ~/backend; BusyBox shell (no grep --exclude-dir), no php on the SSH box — site runs PHP 8.5.13 in Docker (FPM).
- NOT downloaded on purpose: backend/site.local.php (telegram token, admin hash, deploy_key, metrika oauth; README says admin password sits in a comment) and backend/data/ (leads.sqlite with clients' PII, sessions, cabinet.key). Local config should be built from a template via `vault render`.
- Previous dev (README mentions OSPanel, PHP 8.0, tools/deploy.ps1) — source repo never received; we took over maintenance.
- Quirks: `vault ssh` args pass through vault.cmd, so `|`, `>`, `{}` in the remote command break — keep remote commands simple. git push from Claude's shell needs `GCM_INTERACTIVE=true`, `GIT_TERMINAL_PROMPT=1` (credential is now stored in Windows).
- 2026-11-24: Telegram set up per client's spec — new bot (token in vault TELEGRAM_BOT_TOKEN, bot id 9202692454, got persistent 429 even after revoke; user must revoke again since token was shared with a friend), group chat_id -1003914786761 written into prod site.local.php (backup site.local.php.bak-20261123-214453). Prod hosting (Timeweb SPb) CANNOT reach api.telegram.org → leads get tg_status "error: timed out", form responds ~10 s. Test lead #7 "ТЕСТ Claude (удалить)" in prod DB. User is waiting for client's decision before plan B (Cloudflare Worker relay + shorter curl timeout, or email) or rollback — don't do either unasked.
- UPDATE 2026-11-24 night: switched to EMAIL. Commit 406b781 adds app/notify.php (notify() → SMTP + Telegram, short TG timeouts), deployed to prod (code backup data/backups/code-before-mail-20261124.tgz). Prod config: smtp.yandex.ru:465, user/mail_to info@molvageo.ru, password from vault SMTP_PASSWORD (Yandex app password); Telegram token/chat_id cleared again (config backup site.local.php.bak-20261123-223837). Test lead #8 → tg_status "sent", email arrived. Form responds ~4.8 s (SMTP is synchronous) — possible improvement: fastcgi_finish_request() before notify. Test leads #7, #8 in prod DB.
- Prod leads: #1–3 demo (ip='demo'), #4–6 (19.10, 04.11, 10.11) look like real unanswered customers.
- phpinfo page: internal files return 404 publicly; phpinfo likely seen in hosting panel.

Related: [[vault-pending-backup]], [[projectvault]].
