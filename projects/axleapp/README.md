# AXLE — платформа ботов и CRM для заведений

SaaS для кафе, баров, кальянных, ресторанов и компьютерных клубов: база гостей, лояльность, брони, аналитика.
С гостем — карты Wallet, боты Telegram, MAX и ВКонтакте, гостевое веб-приложение. Одна точка или сеть:
Organization → Venues → общие Customers. Кассы: Axle POS, iiko, Gizmo.

- **Прод:** axleapp.ru, `main` == прод. Платящих клиентов пока нет: тестовая Smoke Time (org 1 — не демо), демо-витрина, бета-клиенты.
- **Код:** `C:\Projects\axleapp`, репозиторий `git@github.com:NavaTOR314/axle-app.git`. До 27.11.2026 вёл Фрэнк, передал на ведение.
- **Стек:** PHP 8.5, Slim 3, Twig, Illuminate Query Builder (без Eloquent), MySQL `tgbot_new`
  (схема — `backend/database/schema.sql`, миграции — `backend/database/migrations/`); Twig + острова Vue 3 без сборки, кит `backend/public/axle-ui/`.
- **Модуль** = `backend/App/Api/<Feature>/<Feature>.php` (логика, наследует `App\Model`) + `<Feature>Controller.php` (тонкий).
  Роуты — `backend/routes/api.php`, гейты — `backend/config/middleware.php`. Внешние платформы — только через адаптеры
  и реестры: `App/Messenger/`, `App/Pos/`, `App/Sms/`, `App/Pay/`.
- **Тесты:** `backend/tools/<feature>_test.php` (CLI, `XDEBUG_MODE=off`, `AXLE_TEST` гасит живые уведомления); линтеры
  `lint_invariants.php`, `setup_lint.php`, `nurture_lint.php`; моки — `backend/tools/*_mock/`.

## Где что лежит

- **Правила модулей** — `rules/<модуль>.md` (16 шт.), подхватываются сами по путям. Какой модуль в каком правиле,
  стек целиком и все сквозные инварианты — `notes/module-map.md`.
- `specs/OPS.md` — локалка, туннель, прод, деплой, миграции. `specs/GOTCHAS.md` — готчи площадок, касс, Wallet, UI, прода.
- `specs/*_SPEC.md` — ТЗ фич (у модулей названы в их правилах); `specs/design/` — дизайн; `specs/CONTENT_PLAYBOOK.md` —
  обязательно перед статьёй или постом.
- `SECURITY_CHECKLIST.md` — чек-лист безопасности для каждой фичи.
- `TODO.md` (бэклог), `specs/JOURNAL.md` (хроника до передачи, 1 млн знаков) — только искать (`git grep`), не читать целиком.
- `backend/docs/README.md` — как править пользовательскую документацию.
- Устарели: корневые `README.md`, `PROJECT_SUMMARY.md`, `AUTH_FLOW.md`, `QUICKSTART.md` — верить коду и базе.
- Приёмка от Фрэнка — `notes/intake-2026-11-27.md`; дежурный бот и запуск у нас — `notes/desk-and-local-run.md`;
  прежний CLAUDE.md целиком — `notes/archive/CLAUDE-2026-11-27.md`.
- SEO-хаб — отдельный проект Базы `seohub`; в AXLE от него только «сторона сайта» (TODO §78).
