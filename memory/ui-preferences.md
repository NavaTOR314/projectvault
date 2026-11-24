---
name: ui-preferences
description: How the user wants interfaces built — no full reloads, short Russian names, minimal list info, no unclear buttons, no premature dashboards
metadata:
  type: feedback
---

The user expects modern, app-like UX. They were blunt about these points (2026-11-25):

- **No page reloads or flashing «Загрузка…» on switching.** Cache the data, show it instantly and refresh it in the background.
- **Short human names in Russian** («Сброс контекста», «Ревизия станции»), not technical slugs or long descriptions.
- **Lists show only the name.** Extra info in list items is noise.
- **No buttons whose purpose is unclear** («Подключить всё к Claude»). Do it automatically instead.
- **Long sidebars must not push sections out of view.** Use tabs or segments (e.g. Скилы | Агенты).
- **No dashboard until there is real content for it.** Blocks must have proper spacing.

**Why:** they read the UI as a daily working tool and judge it like a product, not a prototype.

**How to apply:**
- Verify UI in a demo instance launched exactly like production (pythonw, no console). Under pythonw, git and php calls without CREATE_NO_WINDOW pop terminal windows.
- Check switching speed and empty states before showing the UI to the user.

Related: [[station-architecture]].
