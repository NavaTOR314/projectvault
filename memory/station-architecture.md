---
name: station-architecture
description: Station (ProjectVault) state — the spec, key mechanisms, what is built, what is next
metadata:
  type: project
---

The station is a git repo at C:\Projects\ProjectVault. The spec is docs/ARCHITECTURE.md (§7 covers the UI), the orchestrator role is docs/ORCHESTRATOR.md, and the code is station.py, station_api.py and vault.py.

- **Projects.** Project knowledge lives in projects/<id>/. Client repos get only code and README; `vault init` writes nothing into the project folder. Claude's per-project memory is a junction into projects/<id>/memory, and the station-level memory is a junction into memory/.
- **Hooks:**
  - SessionStart → `vault context --hook`;
  - UserPromptSubmit → retro trigger, only on a short standalone «контекст» / «сбросим контекст»;
  - PreToolUse → "ask" on edits to project.json and actions/.
- **Gates.** `vault do` needs check stamps for HEAD and a clean tree, and respects hours/days and project locks. Guarded secrets go out only via do/ssh.
- **UI v2 (25.11).** Tabs: Проекты, Скилы и агенты, Доступы агентов, Личное, Журнал доступа, Настройки (docs and memory live there).
  - Data is cached and refreshed in the background.
  - Skills and agents sync to Claude automatically.
  - Display titles come from the first «# » heading.
- **What the auto-mode classifier denies Claude:** copying policy files, and a real prod deploy without the user's explicit OK. Give the user a command instead.
- **Pending:**
  - stage 3 — an MCP server for Codex/Gemini;
  - a separate window instead of the browser (stage 6).
- **Next big track: seohub.** See projects/seohub/notes/plan.md. Cut its skills and the «SEO-исполнитель» agent into the station, then rebuild it as our own product for client SEO.

Related: [[projectvault-location]], [[ui-preferences]], [[molva-geo-project]].
