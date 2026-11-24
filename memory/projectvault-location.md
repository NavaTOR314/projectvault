---
name: projectvault-location
description: Where the vault program and its data live since 2026-11-25, and why not in %LOCALAPPDATA%
metadata:
  type: project
---

Since 2026-11-25 the vault program lives in C:\Projects\ProjectVault and its data in the `data` subfolder of it. User asked to keep everything for it in one folder under C:\Projects.

**Why:** Claude desktop is an MSIX (Store) app, so Windows virtualizes %LOCALAPPDATA% for its child processes. A vault server started from Claude wrote to %LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\ProjectVault. The desktop shortcut saw the real, empty folder and offered «Создание сейфа». It looked like total data loss.

**How to apply:**
- Never put data the user must see into %LOCALAPPDATA% from Claude-launched processes.
- Old copies were kept as extra backups: the package LocalCache folder and %USERPROFILE%\ProjectVault-Data. The old program folder Documents\ProjectVault is also still there; delete only with the user's OK.
- The server now refuses /api/setup when a vault exists in a legacy place.

Related: [[projectvault]], [[vault-pending-backup]].
