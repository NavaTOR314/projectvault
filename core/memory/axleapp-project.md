---
name: axleapp-project
description: AXLE (axleapp.ru) — крупный проект от друга Фрэнка; где лежит, как устроен, как не спалить секреты, что дальше
metadata:
  type: project
---

**Что это.** AXLE — SaaS для заведений: боты, CRM, брони, кассы. 27.11.2026 Фрэнк, друг пользователя, передал проект на ведение. Разрешил брать себе любые его наработки по нейросетям.

**Где лежит:**
- код — `C:\Projects\axleapp`, репозиторий `git@github.com:NavaTOR314/axle-app.git`, `main` = прод;
- библиотека в Базе — `projects/axleapp/`: `notes/intake-2026-11-27.md` (приёмка), `notes/desk-and-local-run.md`;
- нетронутая копия от 27.11 — `C:\Backups\axleapp-2026-11-27`; карантин — `C:\Backups\axleapp-junk-2026-11-27`.

**Секреты:**
- папки `secrets/` и `backend/config/secrets/` закрыты целиком (`vault protect` папки);
- `config.php` и `config.example.php` закрыты как файлы, в проекте и в копии;
- по коду искать только `git grep`;
- команда, где упомянуто имя закрытого файла (или `.env`), блокируется хуком, даже если это `grep`-шаблон.

**Устройство.**
- С 27.11 память проекта — в Базе по общей схеме (README, rules, status, `notes/module-map.md`); CLAUDE.md из кода убран (копия — `notes/archive/`). Правила модулей — `projects/axleapp/rules/`, в коде `.claude/rules` — связка на них.
- «Дежурный бот» (`.claude/desk/`) отвечает ТП в админ-боте, Фрэнк его пока не выключил.
- У Фрэнка всё было на OSPanel, в 37 файлах зашит путь `C:\OSPanel\domains\tgbot.axle-crm.local`.

**Дальше:** поднять проект локально — MySQL, база из `schema.sql`, тесты. До этого спросить Фрэнка про локальный `config.php`. Потом принять дежурного; к тесту Фрэнк выключает своего.

Related: [[station-architecture]], [[human-tone-bots]], [[clarify-before-judging]].
