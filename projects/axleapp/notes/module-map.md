# Карта модулей AXLE и сквозные инварианты

Перенесено из CLAUDE.md папки кода 27.11.2026 без изменений (разделы «Стек и структура», «Карта модулей»,
«Сквозные инварианты»). Читать по требованию; в каждую сессию идёт короткая версия — `README.md` и `rules.md`.
Правила модулей — `rules/<файл>.md` в библиотеке проекта (в папке кода — `.claude/rules`, это связка).

## Стек и структура

- PHP 8.5, Slim 3, Twig, Illuminate 13 **Query Builder** (без Eloquent). MySQL `tgbot_new`,
  схема — `backend/database/schema.sql`, миграции `backend/database/migrations/` (`;` в
  комментариях ломает раннер прода — линтер).
- Фронт: Twig + **острова Vue 3** без сборки; кит `backend/public/axle-ui/` с i18n (деньги в
  минорных единицах, формат при рендере). Решение по стеку — остаёмся до чекпоинта «денежный
  контур живой»; динамика через JSON-эндпоинты, `PageApp` — чистые data/methods.
  Правила кабинета — `.claude/rules/cabinet-ui.md`.
- **Модуль** = `backend/App/Api/<Feature>/<Feature>.php` (логика, наследует `App\Model`,
  БД через `$this->TG->table(...)`) + `<Feature>Controller.php` (тонкий, Twig или JSON).
  Роуты — `backend/routes/api.php`, гейты — `backend/config/middleware.php`.
- Внешние платформы — только через адаптеры и реестры: мессенджеры `App/Messenger/`
  (`Platforms`), кассы `App/Pos/` (`Systems`), SMS `App/Sms/`, платёжные провайдеры `App/Pay/`
  (`Providers`).
- Общие сервисы `App/`: `Media`, `RateLimit`, `ExchangeLog` (журнал обмена, маскирует
  секреты), `Crypto` (AES-256-GCM, ключ `app.secret_box_key`; ключи платёжных магазинов
  клиентов лежат ТОЛЬКО шифром, ключи касс исторически открытым текстом — перевести отдельным
  заходом), `Utm`, `TwigVueGuard`, `Markdown`, `DaData` (юрлицо по ИНН из реестра), `Image` (пересборка картинок: GD или Imagick,
  поворот по EXIF, кадр), `SafeFetch` (GET по адресу от кассы или клиента с защитой от SSRF),
  `Kkm` (очередь печати нашей кассы: чеки подписки и комиссий с чаевых), `AfterResponse` (работа следом за ответом
  человеку: бронь — в кассу, не дожидаясь крона).
- Тесты — `backend/tools/<feature>_test.php` (CLI, `XDEBUG_MODE=off`, `AXLE_TEST` гасит живые
  уведомления; свои данные — в транзакции, не на живых id); линтеры `lint_invariants.php`,
  `setup_lint.php`, `nurture_lint.php`. Моки внешних систем — `backend/tools/*_mock/`,
  серверы — `.claude/launch.json`. Локалка, вход в кабинет, прод — `specs/OPS.md`.

## Карта модулей

Для каждого модуля правило `.claude/rules/<файл>.md` хранит ⚠️-инварианты, ТЗ и тесты.

| Область | Модули | Правило |
|---|---|---|
| Вход, сессия, команда, приглашения, VK ID, админ-мини-апп | `Auth` (`Entry` — чистый резолвер маршрута), `AdminBot`, `User` (`Member`, `Role`, `Invite`, `Accounts`, `UserChannels`) | `rules/auth.md` |
| Мастер настройки, гид ▶, тур, онбординг | `Setup` (+ `Guide`, `Gift`), `Tour`, `Onboarding` | `rules/onboarding.md` |
| Организации и точки | `Organization` (slug, соцсети, `ensureSlug`), `Venue` (+ юрлицо точки) | — |
| Гости, связки с площадками, склейка, удаление аккаунта, загрузка из файла, журнал, бонусы, рефералка | `Customer` (+ `Merge`, `PosMerge` — объединение клиентов в кассе, `Erase`, `Import` + `ImportReader`), `Subscriber`, `WebHook`, `GuestLog`, `Loyalty` (+ `Lots`, `Levels`), `Referral`, `CustomerMetrics` | `rules/customers.md` |
| Площадки: реестр, адаптеры TG/MAX/ВК, связь с Bot API, диагностика | `App/Messenger/` (`Platforms`, `TelegramConnect`, `AppRoute`), `Bots`, `AdminNotify` | `rules/messenger.md` |
| Гостевое приложение и сайт заведения `/o/{имя}/`, нижняя панель, избранное, вход на сайте, поиск, тема | `Client` (+ `Sections`, `Theme`, `Pwa`, `Push`, `CardImage`, `SiteSession`), `Hub` (+ `LegalDocs`, `Seo`) | `rules/guest-app.md` |
| Общение с гостем: лента, диалоги, рубрики | `Chat` (`Thread`, `Categories`), `guest-feed.js` | `rules/chat.md` |
| Брони, заказы, формы заказа, статусы, залы и схема, предоплата, прайс и расчёт | `OrderForm` (движок `Engine`, сборка `Assembly`, `Check`, `Rules`, переезд `Migrate`/`Verify`), занятость `Order\Holds`, `Booking` (`Rooms`, `Availability`, `Map`, `Prepay`, `PosImport`), `Order` (`OrderStatus`, `Money` — деньги заказа, `PosLink` — документ кассы → заказ, `PayMethods` — способы оплаты кассы), `Price` (+ `Offers`, `Photos` — фото позиций: наша копия, кадр 3:2, очередь) | `rules/booking.md` |
| Приём оплат от гостей: магазин заведения, назначения, «оплачено», возвраты; чаевые через процессинг платформы B2P | `Payment` (`Purposes`, `PaymentController`), `Tips` (+ `Payouts` — распределение платежа, `Withdrawals` — копилка и вывод, `Receipts` — чек на каждую нашу комиссию, `PayoutMethods` — привязка карты вывода), `App/Pay/` (`Providers`, `B2pProvider`, `B2pClient`), `App\YooKassa` | `rules/payments.md` |
| Автоматизация и сценарии бота, меню бота | `Automation` (`Catalog`, `Events`, `Scan`, `Delivery`, `Seat`, `Owner`, `BotScenario`, `Folders`; каналы заведения — `Channel`, `ChannelRun`), `BotMenu` (+ `Legacy` — меню до переезда, `Migrate` — переезд и сверка), `flow-canvas.js`, `btn-rows.js` | `rules/automation.md` |
| Карты Wallet | `Wallet` (+ `WalletPush`, `Moderation`, `CardLink`) | `rules/wallet.md` |
| Тарифы, подписка, рассрочка, оплата по счёту, промокоды, подарочный код, партнёрка | `Tariff` (`Features`, `Lock`), `Billing` (+ `Installment`, `Invoice`, `InvoiceDoc`, `TBank`), `Promo` (+ `Gift` — доступ по коду без оплаты), `Partner` | `rules/money.md` |
| Кассы: реестр, Axle POS, Gizmo, iiko, публичный API | `App/Pos/` (`Systems`, адаптеры), `Pos` (ядро), `PosQueue` (очередь записи: брони и деньги на платёж), `AxleCrm`, `Gizmo`, `Iiko`, `PosOptions`, `OrgPos`, `PublicApi` | `rules/pos.md` |
| Колокольчик и разбор проблем организаций, диалоги с клиентами сервиса, диалог сотрудников с Claude, почта поддержки, дожим, бэк-офис, журнал организации, заявки, смены, аналитика, когорты | `Notice` (`Triage` — что горит, `TaskLinks` — задача Вишлиста закрывает проблему), `Dialog` (`Outbox`, `Scenarios`), `Desk` (диалог с Claude в админ-боте, `.claude/desk/`; `Look` — чтение базы прода для Claude), `Mail` (почта поддержки: `Send`, `Drafts`; IMAP и разбор письма — `App/Mail`), `Nurture`, `Admin` (`Staff`, `Clients`, `OrgCard`, `UtmSets`, `Growth`, `Trendwatch`, `B2p`, `Srez`), `OrgLog`, `Lead` (+ `Consult`), `Shift`, `Analytics`, `Cohort`, `Dashboard` | `rules/backoffice.md` |
| Вишлист, патч-ноут, публикации, медиаплан, блог, документация, демо, лендинг, съёмка | `Wishlist`, `Changelog` (+ `Shot`), `Publication` (`ChannelPost`, `Mediaplan`), `Blog`, `Docs`, `Demo` (`DemoSeeder`, `ClientSeeder`), `IndexController` | `rules/content.md` |
| Акции и новости: запись, страница и поиск, анонс сценарием, очередь рассылки, согласие на рекламу | `Post` (+ `PostImage`, `PostController`), `Automation\Broadcast`, `Customer\Consent`, `Venue\LegalAsk` | `rules/posts.md` |
| Кабинет: кит, шаблоны, Vue-острова, навигация | `axle-ui/`, `cabinet.js/css`, `templates/pages/`, `TwigVueGuard` | `rules/cabinet-ui.md` |
| SMS | `App/Sms/` (провайдеры SMSC.ru, SMS.ru) + `Sms` | — |

### Сквозные инварианты (нарушаются из неожиданных мест — поэтому здесь, а не в правилах)

- **Баланс бонусов меняет только `Lots`**; баланс кассы принимает `Pos::takePosBalance` → `Lots::applyPosBalance`
  (итогом) и `Pos::takePosOps` → `Lots::applyPosOps` (операциями кошелька, iiko); журнал бонусов — очередь в кошелёк
  кассы (`pos_state`, статусы пишет только `Lots`). (линтер)
- **Уровень гостя считает только `Loyalty\Levels`** из `customer_metrics` и лестницы — записанного уровня нет;
  о смене уровня помнит журнал `level_changed` (`to_id`), правка лестницы молчит. (линтер)
- **Связка гость–площадка — строка `customer_channels`**, писатель один — `Customer`; сотрудник —
  `user_channels`. Колонки `telegram_id/max_id` исторические. (линтер)
- **Имя площадки вне `App/Messenger/`, имя кассы вне `App/Pos/` и `App/Api/Pos/` — красный
  линтер.** Ветвление — только по возможностям (`Platforms::can`, `OrgPos::can`).
- **Удалять гостя может только `Customer\Merge`**; `Merge::TABLES` сверяется со `schema.sql`. (линтер)
- **Гостю, удалившему аккаунт, не пишет никто** (GUEST_ERASE_SPEC): проверка одна — `Erase::silenced`, стоит в каждом
  транспорте; карточка и учёт остаются, связка хранит отпечаток вместо id площадки; вернуть карточку может только сам гость. (линтер)
- **`customer_log` пишет только `GuestLog::write`, `org_log` — только `OrgLog::write`.** (линтер)
- **Проблему колокольчика закрывает и отмечает только `App/Api/Notice`** (`resolved_*`, `help_*`, `contacted_at`; привязки к задачам —
  `TaskLinks`), вид кода — поле `kind` реестра; «что горит» — одно правило `Notice\Triage` для списка, карточки, пуша и Claude. (линтер)
- **Деньги брони считает только сервер** (`Price\Offers::quote`); сумма из запроса игнорируется.
- **К магазину заведения ходит только модуль оплат; «оплачено» выпускает одна дверь**
  (`Payment::applyStatus`, условный `settled_at`) — один раз на платёж. (линтер)
- **Гость уезжает в кассу в момент, когда даёт телефон** (`Pos::syncCustomerOut` в
  `Customer::updatePhoneByChannel`); номер строкой из приложения не принимаем — по телефону
  склеиваются карточки.
- **Чем опознают гостя — решает касса** (`scanIdentity`), единственная точка — `Pos::scanCode`
  (QR приложения и штрихкод Wallet).
- **Свободный текст бот не читает** — `Thread::openForIncoming` единственное место решения.
- **Ответ на действие гостя уходит всегда, инициатива ждёт** владельца разговора и тихих часов;
  гостю без канала сценарий не пишет (`Delivery::reachableIds`).
- **Все точки отправки гостю пишут в ленту** (`MESSAGES_SPEC`); любое сообщение клиенту
  сервиса — через `Outbox`. (линтер)
- **Сообщение гостю о брони — только системный сценарий Автоматизации** (`Catalog::SYSTEM`,
  `System::ensure`): бронь эмитит событие (рождение, статус с `by`, «Скоро бронь»), сама не пишет. (линтер)
- **Меню бота пишет только `BotMenu`** (раскладка `menu_buttons`, ответы — строки `automations.menu_code`; `BOT_MENU_SPEC`),
  **ответ на кнопку меню — только сценарий Автоматизации** (`button.clicked`, кнопка без ответа — `menu.unanswered`); до уборки
  В организации без отметки `bot_menu_v2` работают по-старому — `BotMenu\Legacy`. (линтер)
- **Новая продаваемая функция — гейт `Tariff::on`/`Lock::for` + запись в `Features::LIST`**, и
  наоборот. (линтер)
- **Один компонент — одна разметка**: `guest-feed`, `client-feed`, `venue-map.js`, `_hub_blocks.twig`,
  `AxleCols`, `AxleGuide`, `order-card`, `AxleBtnRows` (кнопки сообщения и меню бота), `AxleTimeWheel` (барабан времени) — вторых копий не заводим.
- **Время касс — UTC** (касса Axle шлёт UTC; человеку и часам — только `Venue\VenueTime`), **день отчёта — дата
  открытия смены в поясе точки** (`pos_receipts.op_date`, пишет только `Pos\OpDay`); брони и заказы — время точки (у кассы Axle брони — UTC, переводит `AxleCrm`);
  журналы и база — UTC (`config timezone +00:00`; сидеры ставят `SET time_zone='+00:00'`). Пояс точки — одна дверь
  `Venue::setTimezone` (список, подтверждение). (линтер)
- **`sale_*`, `own_sort`, `can_change_quantity`, `guest_hidden`, `adult` — наши поля прайса**, синк кассы их не пишет
  (структурно: нет в наборах полей импорта). (линтер)
- **Счёт зачитывает только `Billing\Invoice`** (→ `Billing::settleInvoice`), к API Т-Банка ходит
  только `Billing\TBank`; счёт и акт — запись со снимком, файлов документов нет. (линтер)
- **Статусы «готово» в ТЗ не считаются сделанными**: окно отправки, лимит, порог — в коде и тесте.
- **Денежные поля заказа пишет только `Order\Money`** (`payment_status` = оплата заказа, не предоплаты);
  **читатели `orders` фильтруют тип** — там и брони, и заказы кассы; **документ кассы привязывает к заказу
  только `Order\PosLink`**, писатели документов зовут его `onDocument`; **оплаты документа кассы по
  категориям — одно правило `Money::docPays`** (сверка, шторка, «Оплаты дня»). (линтер L1, L2, L5, L6)
- **Реквизиты заведения — юрлицо ТОЧКИ** (`venues.legal_*`, вариант реестра, миграция 114): из него реквизиты
  визитки, оферта и политика ПД, плательщик счёта клиента и допуск к ЮKassa; `organizations.legal_*` не читаем.
- **Заказ — одна сущность** (решение Фрэнка 08.10, не переоткрываем; `ORDER_MODEL_SPEC`): бронь, счёт стола,
  продажа на стойке, пополнение депозита — типы заказа (`orders.kind`); «оплата» — денежная запись по заказу;
  «чек» — фискальный документ оплаты (ЮKassa / касса / нет), заказ этим словом не называем.
- **Реклама гостю — только уровнем `ads`** (`Delivery`): только с `ads_consent = 1`, с «Отписаться», не больше
  `ADS_PER_WEEK` за 7 дней; новости — `info`, всем подписчикам. **Согласие пишет только `Customer\Consent`**,
  строка приветствия — `Consent::notice` с версией, частота в текстах — только фишкой `{частота}`. (линтер)
- **Массовая отправка — только очередь `Broadcast`**: `Scan` и анонс записи раздают, шлёт очередь (лимит
  площадки, 429, «Остановить», тихие часы). **Запись говорит с гостем только сценарием Автоматизации**
  (`automations.post_id`), дверь анонса одна — `Post::announceDue`; `org_posts` пишет только `Post`. (линтер)
- **Бот не подключается без юрлица точки** (`Bots::connectNewBot` → `need_legal`, шаг мастера `venue_legal`):
  из реквизитов собираются оферта, политика и согласие на ПД для первого сообщения бота.
- **Своё меню у каждой точки** (`NETWORK_MENU_SPEC`): опция `menu_per_venue` ⇔ у каждой строки прайса точка (выкл ⇔ у
  всех 0); меню точки читают одной дверью `Price::groups/positions` и `Offers` с точкой; опцию пишет только
  `Price\VenueMenu`; эталон кассы в опции — только гости. (линтер М1, М2)
- **Занятость мест — одна таблица `res_holds`, пишет только `Order\Holds`** (и проекцию `order_places`); кто сидит за местом (касса с `occupancy`) — наложение при чтении в `Holds`, не строки; формы заказа пишет
  только `OrderForm`, обещания брони формы (`order_terms`) — только движок; в шапке `orders` новых JSON/TEXT нет. (линтер Ф-Л1–Ф-Л7)
