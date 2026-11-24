---
name: vault-pending-backup
description: Off-PC vault backup and BitLocker are postponed until the user has 2-3 projects in the vault — remind them then
metadata:
  node_type: memory
  type: project
  originSessionId: 7a57cecb-d9dc-4ac7-bb32-c984da459a0f
  modified: 2026-11-23T18:26:08.663Z
---

As of 2026-11-24 the vault (ProjectVault, `vault doctor` all OK) holds 1 project (molva-geo). The master password is saved in the user's own password manager.
Postponed by the user's choice:
- `vault backup <флешка или облачная папка>` — off-PC copy (all backups currently on the same PC)
- BitLocker on C: — currently OFF (checked via Shell.Application BitLockerProtection=2); user must enable it themselves and keep the recovery key off-PC

**Why:** user wants to wait until they add "хотя бы парочку проектов".
**How to apply:** when the vault has ≥2–3 projects (see `vault list`), remind them in Russian and offer to run `vault backup`. Related: [[projectvault]], [[language-russian-ui]].
