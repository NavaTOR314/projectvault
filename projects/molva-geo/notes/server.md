# Сервер и хостинг

- **Хостинг:** Timeweb, Санкт-Петербург (AS9123). IP 2.59.40.221, домены molvageo.ru и www.molvageo.ru.
- **Доступ:** SSH/SFTP `molvageo-ru@2.59.40.221`, порт **2255**, по ключу. В сейфе: `SFTP` (сервер), `DEPLOY_KEY` (ключ служебных адресов сайта).
- **Файлы:** `~/backend` — корень проекта; веб-корень — `public/`. Домашняя папка закрыта на запись (временные файлы — в `~/backend`).
- **Окружение:** SSH-контейнер на BusyBox 1.37 (wget, nc, tar, md5sum; нет curl, php, sqlite3). Сайт — отдельный Docker-контейнер, PHP 8.5.13 FPM.
  `open_basedir`: `/app/molvageo.ru/backend`, `/public_upload`, `/tmp`; `sys_get_temp_dir` не записываемый (код его не использует).
- **Исходящие:** ya.ru, google.com, smtp.yandex.ru:465/587 — открыты; api.telegram.org — **закрыт** (оба IP, таймаут); api-metrika.yandex.net — проверить отдельно.
- **Почта домена:** Яндекс 360 (MX mx.yandex.net). Отправка заявок — с info@molvageo.ru по паролю приложения.
- **Служебные адреса сайта** (по `?key=DEPLOY_KEY`): `/api/health` (состояние), `/api/opcache-reset`, `/api/demo` (POST, демо-данные).
- **Наружу не видны** (404): `data/`, код, тесты, README. `http://www.molvageo.ru` — пустой ответ (поправить в панели).
- **Копии на сервере:** `site.local.php.bak-20261123-214453`, `site.local.php.bak-20261123-223837` (права 600),
  `data/backups/code-before-mail-20261124.tgz` и далее — копии перед каждой выкладкой.
