---
name: station-architecture
description: Station (ProjectVault) stage 2 is built — where the spec lives, the key mechanisms, and what is still pending
metadata:
  type: project
---

Since 2026-11-25 the station is a git repo at C:\Projects\ProjectVault. The spec is docs/ARCHITECTURE.md and the orchestrator role is docs/ORCHESTRATOR.md. Code lives in station.py plus vault.py commands: projects, context, init, note, check, do, claim, release, sync.

- Project knowledge lives in projects/<id>/: project.json, README, rules, journal, notes, memory and actions. Client repos get only code and README; `vault init` writes nothing into the project folder.
- Claude's per-project memory dir is a junction into projects/<id>/memory.
- Hooks in ~/.claude/settings.json:
  - SessionStart runs `vault context --hook`.
  - UserPromptSubmit runs `vault context --prompt-hook`; «контекст» / «сбросим контекст» trigger skills/session-retro.
  - PreToolUse returns "ask" on edits to project.json and actions/.
- Gates: `vault do` needs check stamps for HEAD and a clean tree, and respects hours/days and project locks. Guarded secrets (molva SFTP, DEPLOY_KEY) are released only via do/ssh.
- The auto-mode classifier denies Claude both copying policy files and running a real prod deploy. Have the user run those, or get their explicit OK.
- Old vault copies were sent to the Recycle Bin on 2026-11-25 via `vault legacy --remove`; the user approved it.
- Still to do, approved by the user: send C:\Users\Admin\Documents\ProjectVault (the old program copy) to the Recycle Bin. It was locked by the running Claude session; do it at the start of the next session after a Claude restart (`vault._to_recycle_bin`).
- Pending, with the user's OK:
  - stage 3, an MCP server for Codex/Gemini;
  - the recommended skills: project-onboarding, php-sftp-deploy, site-audit, secret-rotation, client-report.

Related: [[projectvault-location]], [[molva-geo-project]].
