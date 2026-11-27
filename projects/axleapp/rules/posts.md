---
paths:
  - "backend/App/Api/Post/**"
  - "backend/App/Api/Automation/Broadcast.php"
  - "backend/App/Api/Customer/Consent.php"
  - "backend/App/Api/Venue/LegalAsk.php"
  - "backend/templates/pages/org_posts.twig"
  - "backend/templates/pages/org_post_edit.twig"
  - "backend/templates/client/post.twig"
  - "backend/templates/client/posts.twig"
  - "backend/templates/client/_promos_strip.twig"
  - "backend/templates/client/_news_list.twig"
---

# Акции и новости, очередь рассылки, согласие на рекламу

`App/Api/Post` — `Post` (запись: адрес, видимость, состояние, предупреждения, анонс, отчёт) +
`PostImage` (оригинал и кадры) + `PostController` (кабинет `/organization/{id}/posts/`, право
`posts.manage`); очередь `Automation\Broadcast` (`automation_dispatch`); согласие `Customer\Consent`
(`customers.ads_consent`, `customer_consents`); окно «Укажите ИНН» `Venue\LegalAsk`. ТЗ
`specs/NEWS_PROMO_SPEC.md`, ресерч `specs/research/NEWS_PROMO_RESEARCH_2026-10.md`, миграция 121.
Тесты `post_test` (40), `broadcast_test` (19, мок 8784), `consent_test` (40, мок 8784),
`legal_ask_test` (18).

- ⚠️ **Запись — только содержание.** Гостю пишет сценарий Автоматизации с `post_id` (триггер
  `post.published`, заперт на «эту запись»), его правит блок «Отправка гостям» через
  `Post::saveAnnouncement` → `Automation::save`. Уровень доставки — по типу записи (акция `ads`,
  новость `info`), сервер не даёт его сменить. Дверь анонса одна — `Post::announceDue` (условный
  UPDATE `announced_at`, один раз на запись); завершившаяся до анонса акция — без рассылки.
- ⚠️ **Акции и новости у гостя не смешиваются** (решение Фрэнка 12.10): лента «Сейчас действует»,
  бейджи, раздел и кнопка меню «Акции» — только акции; у новостей свой раздел и блок «О нас».
- ⚠️ **Блок «Отправка» — «Куда: Бот · Канал · Канал и бот»** (CHANNEL_POSTS §5.12): `to` пишет `saveAnnouncement` в
  действие сценария записи; пост в канал выходит в `announceDue` до раздачи гостей. «Снять с публикации» — окно с
  галочками каналов, удаление записи снимает посты сама (`ChannelRun::retractForPost`); переходы из канала — `ch_<площадка>`.
- ⚠️ **Сохранение в кабинете — содержание черновиком → анонс → публикация** (`PostController::save`):
  не сохранился анонс (нет `{ссылка}`, нет каналов) — запись не выходит без обещанной рассылки.
  Пока рассылка идёт и за минуту до старта текст сообщения не правится (`announceLocked`).
- ⚠️ **Очередь рассылки** — для всех плановых сценариев: `Scan` и анонс раздают
  (`enqueue`, UNIQUE сценарий + гость + ведро), шлёт `Broadcast::run` последним шагом крона
  Автоматизации (бюджет 40 с, не быстрее `RATE_PER_SEC`, 429 — пауза строке и организации без
  каскада, тихие часы — одним UPDATE, хвост гаснет: сценарий выключен, запись снята или удалена,
  акция кончилась). «Остановить» / «Продолжить» — `stop/resume`, получившие не повторяются
  (антидубль `runFor`). «Разовая дата» выключается, когда её очередь допрошла (`closeOnce`).
- ⚠️ **Реклама — только с `ads_consent = 1`** во всех каналах (`Delivery::reachableIds` и `send`), с
  «Отписаться от акций» (`uns:<post_id>` → `Consent::set(0)`), не больше `ADS_PER_WEEK` за 7 дней.
  Согласие — по оферте при подписке (строка `Consent::notice` в первом ответе бота, версией);
  сотрудник может только выключить. Писатель один — `Consent` (линтер).
- ⚠️ **Право** (Р11): у акции обязательны условия; позиции «18+» (своя пометка или папки выше,
  `Price::adultOf`) к акции не привязываются — сервер отказывает с названием позиции; стоп-слова,
  «похоже на акцию» у новости, латиница — предупреждения, не запрет. Apple Wallet в каналах
  записи вычеркнут; Telegram у акций — риск с `Platforms::adsRiskFrom` (01.01.2027), с этой даты
  снят из каналов по умолчанию.
- ⚠️ **Картинки записей — `img/org-posts/org<id>/`** (не `img/posts/`: там контент репозитория).
  Чужой путь `PostImage::accept` не принимает; смена кадра — новые имена файлов (кэш CF и
  площадок).
- ⚠️ **Превью «Сайт»** — `ClientController::postPreview`: тот же `client/post.twig` и та же
  оболочка (`shell`), что у живой страницы; переход не считается. Превью «Сообщение» —
  `bot-preview.js` с пропом `message`.
- ⚠️ **Бот без юрлица точки не подключается** (`Bots::connectNewBot` → `need_legal`); мастер —
  шаг `venue_legal` (`required`: ни «Пропустить», ни «Пропустить раздел»); работающим — окно
  `LegalAsk::due` из `layout.twig` (функция Twig `legal_ask`): мессенджер есть, юрлица нет,
  член с `venues.manage`/`org.manage`, не демо, раз в сутки (`app_state legal_ask:<org>:<user>`).
- Демо-витрина: `DemoSeeder::ensurePosts` (3 акции, 2 новости, картинки `Demo/assets/posts/`,
  «Коктейли» — «18+»), зовут `run` и `seedPacks`.
- Срез 2 и дальше (не сделано): SMS и Google Wallet в каналах анонса, событие `Event`,
  подсказка при брони, «Подписаться» на странице записи, посты на стену ВК с маркировкой.
