"""MCP-сервер Яндекс Вебмастера для нейросетей Базы.

Запуск (токен — из сейфа, раздел «Агенты и MCP», запись yandex, доступ YANDEX_DATA_TOKEN):
    vault run -g yandex -- python mcp_servers/yandex_webmaster.py

Чтение — статистика, индексация, диагностика. Запись — переобход, карты сайта, добавление и подтверждение
сайта, IndexNow. Удаления сайтов нет. Ответы API отдаются как есть: формат — по живым образцам
(скил yandex-webmaster-metrika).
"""
from __future__ import annotations

import os
import re
import urllib.parse

from mcp_base import HttpError, Server, Tool, http_json, schema

API = os.environ.get("YANDEX_WEBMASTER_API", "https://api.webmaster.yandex.net").rstrip("/")
INDEXNOW = os.environ.get("YANDEX_INDEXNOW_API", "https://yandex.com/indexnow")
TOKEN_VAR = "YANDEX_DATA_TOKEN"
DEVICES = ["ALL", "DESKTOP", "MOBILE_AND_TABLET", "MOBILE", "TABLET"]
NO_TOKEN = (f"Нет токена {TOKEN_VAR}. Сервер запускается через `vault run -g yandex -- …`; "
            "токен пользователь добавляет в сейф Базы сам (раздел «Агенты и MCP», запись yandex). "
            "Порядок получения — скил yandex-webmaster-metrika.")
# Подсказки к кодам ошибок API (скил yandex-webmaster-metrika, «Ловушки»)
HINTS = {
    "HOST_NOT_INDEXED": "сайт молодой — данных ещё нет, это не поломка",
    "HOST_NOT_LOADED": "данные о сайте ещё не загружены — это не поломка",
    "HOST_NOT_VERIFIED": "сайт не подтверждён и не делегирован нашему аккаунту — webmaster_verify_site или права от клиента",
    "HOST_NOT_FOUND": "сайта нет в аккаунте — проверьте адрес через webmaster_sites",
    "HOST_ALREADY_ADDED": "сайт уже есть в аккаунте",
    "INVALID_OAUTH_TOKEN": "токен недействителен или истёк (отладочный живёт ~6 месяцев) — нужен новый в сейфе",
    # Живой ответ 26.11.2026: с одним webmaster:hostinfo доступен только список сайтов (нужен scope COMMON)
    "ACCESS_FORBIDDEN": "у токена нет прав — в приложении нужны оба доступа, webmaster:hostinfo и webmaster:verify, "
                        "и новый токен после их добавления",
    "TOO_MANY_REQUESTS_ERROR": "превышен лимит запросов — подождать",
    "QUOTA_EXCEEDED": "исчерпана суточная квота — подождать до exceeded_until",
    "URL_ALREADY_ADDED": "этот адрес уже в очереди переобхода",
    "SITEMAP_ALREADY_ADDED": "эта карта уже добавлена",
}


def describe(e: HttpError) -> str:
    code = e.body.get("error_code") or e.body.get("code") or f"HTTP {e.status}"
    msg = e.body.get("error_message") or e.body.get("message") or ""
    hint = HINTS.get(code, "")
    if not hint and e.status in (502, 503, 504):
        # 26.11.2026: у molvageo.ru (HOST_NOT_LOADED) добавление карты и переобход — дважды 504, остальное работает
        hint = ("Вебмастер не ответил вовремя. Так бывает у сайта, чьи данные ещё не загружены (HOST_NOT_LOADED); "
                "повторить позже и проверить, не прошло ли (webmaster_sitemaps, webmaster_recrawl_status)")
    return f"Вебмастер ответил {e.status} {code}" + (f": {msg}" if msg else "") + (f" — {hint}" if hint else "")


def _code(e: HttpError) -> str:
    return e.body.get("error_code") or e.body.get("code") or ""


def _domain(url: str) -> str:
    url = url.strip().lower()
    if "://" not in url:
        url = "//" + url
    return (urllib.parse.urlsplit(url).hostname or "").rstrip(".")


class Webmaster:
    def __init__(self, token: str):
        self.token = token
        self.user_id: int | None = None
        self.hosts: list | None = None

    def _http(self, method, path, params=None, body=None) -> dict:
        return http_json(method, API + path, self.token, params, body)

    def uid(self) -> int:
        if self.user_id is None:
            self.user_id = int(self._http("GET", "/v4/user")["user_id"])
        return self.user_id

    def user(self, method: str, sub: str, params: dict | None = None, body: dict | None = None) -> dict:
        """Запрос к /v4/user/{user-id}/…; при INVALID_USER_ID — повтор с available_user_id из ответа."""
        try:
            return self._http(method, f"/v4/user/{self.uid()}/{sub}", params, body)
        except HttpError as e:
            alt = e.body.get("available_user_id")
            if _code(e) == "INVALID_USER_ID" and alt:
                self.user_id = int(alt)
                return self._http(method, f"/v4/user/{self.user_id}/{sub}", params, body)
            raise

    def host_list(self) -> list:
        if self.hosts is None:
            self.hosts = self.user("GET", "hosts").get("hosts", [])
        return self.hosts

    def host(self, site: str) -> str:
        """Сайт → host_id. Принимает host_id («https:molvageo.ru:443»), адрес или домен."""
        site = (site or "").strip()
        if not site:
            raise ValueError("не указан сайт (site): домен, адрес или host_id из webmaster_sites")
        if re.fullmatch(r"https?:[^/:]+:\d+", site):
            return site
        want = _domain(site)
        hosts = self.host_list()
        found = [h for h in hosts if want in (_domain(h.get("ascii_host_url", "")),
                                               _domain(h.get("unicode_host_url", "")))]
        if not found:  # без www и с www — один сайт для пользователя
            bare = want.removeprefix("www.")
            found = [h for h in hosts if _domain(h.get("ascii_host_url", "")).removeprefix("www.") == bare]
        if len(found) > 1:  # http и https одного домена — главное зеркало (main_mirror: null), иначе https
            mains = [h for h in found if not h.get("main_mirror")] or \
                    [h for h in found if h.get("host_id", "").startswith("https:")] or found
            found = mains[:1] if len(mains) == 1 else found
        if len(found) == 1:
            return found[0]["host_id"]
        names = ", ".join(h.get("host_id", "?") for h in (found or hosts)) or "в аккаунте нет сайтов"
        raise ValueError(f"сайт «{site}» не найден однозначно. Доступные: {names}")

    def on_host(self, method: str, site: str, sub: str, params: dict | None = None, body: dict | None = None) -> dict:
        return self.user(method, f"hosts/{urllib.parse.quote(self.host(site), safe='')}/{sub}", params, body)

    def host_get(self, site: str, sub: str, params: dict | None = None) -> dict:
        return self.on_host("GET", site, sub, params)


def _site_urls(host_id: str, urls) -> list[str]:
    """Адреса должны быть страницами этого сайта (с www или без) — защита от ошибки агента."""
    if isinstance(urls, str):
        urls = [urls]
    if not isinstance(urls, list) or not urls:
        raise ValueError("urls — список адресов страниц")
    bare = host_id.split(":")[1].removeprefix("www.")
    bad = [u for u in urls if not str(u).startswith(("http://", "https://"))
           or _domain(str(u)).removeprefix("www.") != bare]
    if bad:
        raise ValueError(f"адреса не с сайта {bare} или без http(s)://: {', '.join(map(str, bad))}")
    return [str(u) for u in urls]


# ---------------------------------------------------------------- чтение

SITE = {"type": "string", "description": "Сайт: домен (molvageo.ru), адрес или host_id из webmaster_sites"}
DATE = {"type": "string", "description": "Дата ГГГГ-ММ-ДД"}
PAGE = {"offset": {"type": "integer", "minimum": 0, "default": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 100}}
URLS = {"type": "array", "items": {"type": "string"}, "description": "Полные адреса страниц этого сайта"}


def t_sites(wm: Webmaster, a: dict):
    return {"hosts": wm.host_list()}


def t_summary(wm, a):
    return wm.host_get(a["site"], "summary")


def t_queries(wm, a):
    body = {"offset": a.get("offset", 0), "limit": a.get("limit", 500),  # по умолчанию API отдаёт 20
            "text_indicator": a.get("by", "QUERY"), "device_type_indicator": a.get("device", "ALL")}
    if a.get("region_ids"):
        body["region_ids"] = a["region_ids"]
    if a.get("contains"):
        body["filters"] = {"text_filters": [{"text_indicator": body["text_indicator"],
                                             "operation": "TEXT_CONTAINS", "value": a["contains"]}]}
    return wm.on_host("POST", a["site"], "query-analytics/list", body=body)


# search-queries/popular и indexing/samples не подключены: живьём 26.11.2026 первый отдаёт пустой список
# при 138 запросах в мониторинге, второй рвёт соединение без ответа.

def t_indexing(wm, a):
    return wm.host_get(a["site"], "indexing/history", {"date_from": a.get("date_from"), "date_to": a.get("date_to")})


def t_in_search(wm, a):
    return wm.host_get(a["site"], "search-urls/in-search/samples",
                       {"offset": a.get("offset", 0), "limit": a.get("limit", 100)})


def t_events(wm, a):
    return wm.host_get(a["site"], "search-urls/events/samples",
                       {"offset": a.get("offset", 0), "limit": a.get("limit", 100)})


def t_diagnostics(wm, a):
    res = wm.host_get(a["site"], "diagnostics")
    probs = res.get("problems")
    if a.get("all") or not isinstance(probs, dict):
        return res
    # Вебмастер перечисляет все проверки, почти все — ABSENT («проблемы нет»); показываем остальные
    found = {k: v for k, v in probs.items() if not (isinstance(v, dict) and v.get("state") == "ABSENT")}
    return {"problems": found, "absent_count": len(probs) - len(found)}


def t_sitemaps(wm, a):
    return {"known": wm.host_get(a["site"], "sitemaps", {"limit": 100}).get("sitemaps"),
            "added_by_us": wm.host_get(a["site"], "user-added-sitemaps", {"limit": 100}).get("sitemaps")}


def t_important(wm, a):
    return wm.host_get(a["site"], "important-urls")


def t_recrawl_status(wm, a):
    return {"quota": wm.host_get(a["site"], "recrawl/quota"),
            "queue": wm.host_get(a["site"], "recrawl/queue", {"limit": 100})}


def t_get(wm, a):
    path = a.get("path", "").strip("/")
    if not re.fullmatch(r"[a-z0-9_-]+(/[a-z0-9_-]+)*", path):
        raise ValueError("path — часть адреса после hosts/{host-id}/, например «search-urls/in-search/history»")
    params = a.get("params") or {}
    if not isinstance(params, dict):
        raise ValueError("params — объект «имя: значение»")
    return wm.host_get(a["site"], path, params)


# ---------------------------------------------------------------- запись

def t_recrawl(wm, a):
    host = wm.host(a["site"])
    done = []
    for url in _site_urls(host, a.get("urls")):
        try:
            r = wm.on_host("POST", host, "recrawl/queue", body={"url": url})
            done.append({"url": url, "task_id": r.get("task_id"), "quota_remainder": r.get("quota_remainder")})
        except HttpError as e:
            done.append({"url": url, "error": describe(e)})
            if _code(e) == "QUOTA_EXCEEDED":  # дальше бессмысленно
                break
    return {"results": done}


def t_add_sitemap(wm, a):
    host = wm.host(a["site"])
    url = _site_urls(host, a.get("url"))[0]
    return wm.on_host("POST", host, "user-added-sitemaps", body={"url": url})


def t_remove_sitemap(wm, a):
    sid = str(a.get("sitemap_id", ""))
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", sid):
        raise ValueError("sitemap_id — из webmaster_sitemaps → added_by_us")
    wm.on_host("DELETE", a["site"], f"user-added-sitemaps/{sid}")
    return {"removed": sid}


def t_add_site(wm, a):
    url = (a.get("url") or "").strip()
    if not re.fullmatch(r"https?://[^/\s]+/?", url):
        raise ValueError("url — адрес главной страницы с протоколом: https://example.ru")
    try:
        r = wm.user("POST", "hosts", body={"host_url": url})
    except HttpError as e:
        if _code(e) != "HOST_ALREADY_ADDED":
            raise
        r = {"already_added": True}
    wm.hosts = None  # список сайтов изменился
    host = r.get("host_id") or wm.host(url)
    return {"host_id": host, **r, "verification": wm.host_get(host, "verification")}


def t_verify_site(wm, a):
    method = a.get("method")
    if not method:
        return wm.host_get(a["site"], "verification")
    return wm.on_host("POST", a["site"], "verification", {"verification_type": method}, body={})


def t_indexnow(wm, a):
    host = wm.host(a["site"])
    urls = _site_urls(host, a.get("urls"))
    key = str(a.get("key", ""))
    if not re.fullmatch(r"[a-zA-Z0-9-]{8,128}", key):
        raise ValueError("key — ключ IndexNow (8–128 знаков a-z, A-Z, 0-9, «-»); файл <key>.txt с ним — в корне сайта")
    proto, name, port = host.split(":")
    body = {"host": name, "key": key, "urlList": urls}
    if a.get("key_location"):
        body["keyLocation"] = _site_urls(host, a["key_location"])[0]
    r = http_json("POST", INDEXNOW, "", body=body)  # без нашего токена
    return {"sent": len(urls), "response": r}


TOOLS = [
    Tool("webmaster_sites", "Сайты в нашем аккаунте Вебмастера (host_id, адрес, подтверждён ли, главное зеркало).",
         schema({}), t_sites),
    Tool("webmaster_summary", "Сводка сайта: ИКС (sqi), страниц в поиске и исключено, число проблем по важности.",
         schema({"site": SITE}, ["site"]), t_summary),
    Tool("webmaster_queries",
         "Мониторинг запросов: по дням показы, клики, позиция, CTR, спрос — по запросам (by=QUERY) или страницам "
         "(by=URL). ТОЛЬКО последние 14 дней — сохраняйте выгрузку, позже её не получить. Нет позиции у дня — "
         "«нет данных», не ноль.",
         schema({"site": SITE, "by": {"type": "string", "enum": ["QUERY", "URL"], "default": "QUERY"},
                 "contains": {"type": "string", "description": "Только строки, содержащие этот текст"},
                 "device": {"type": "string", "enum": DEVICES, "default": "ALL"},
                 "region_ids": {"type": "array", "items": {"type": "integer"},
                                "description": "Регионы: 225 — Россия, 1 — Москва и область; не указано — все"},
                 "offset": {"type": "integer", "minimum": 0, "default": 0},
                 "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 500}}, ["site"]), t_queries),
    Tool("webmaster_indexing_history",
         "История обхода роботом: сколько страниц ответило 2xx, 3xx, 4xx, 5xx (точки только в дни обхода).",
         schema({"site": SITE, "date_from": DATE, "date_to": DATE}, ["site"]), t_indexing),
    Tool("webmaster_pages_in_search", "Страницы сайта в поиске (адрес, заголовок, дата обхода).",
         schema({"site": SITE, **PAGE}, ["site"]), t_in_search),
    Tool("webmaster_search_events",
         "Страницы, которые появились в поиске или выпали из него, с причиной исключения (excluded_url_status).",
         schema({"site": SITE, **PAGE}, ["site"]), t_events),
    Tool("webmaster_diagnostics",
         "Диагностика сайта: найденные проблемы (нет карты, robots.txt, ошибки SSL и др.) с важностью. "
         "all=true — все проверки, включая отсутствующие проблемы.",
         schema({"site": SITE, "all": {"type": "boolean", "default": False}}, ["site"]), t_diagnostics),
    Tool("webmaster_sitemaps",
         "Карты сайта: known — что знает Вебмастер (страниц, ошибок, дата обхода), added_by_us — добавленные нами.",
         schema({"site": SITE}, ["site"]), t_sitemaps),
    Tool("webmaster_important_urls", "Важные страницы (отмеченные в Вебмастере): код ответа, статус в поиске, что изменилось.",
         schema({"site": SITE}, ["site"]), t_important),
    Tool("webmaster_recrawl_status", "Переобход: суточная квота, остаток и очередь заявок.",
         schema({"site": SITE}, ["site"]), t_recrawl_status),
    Tool("webmaster_get",
         "Любой другой GET-метод Вебмастера по сайту: path — часть после hosts/{host-id}/ "
         "(например «search-urls/in-search/history»), params — параметры запроса.",
         schema({"site": SITE, "path": {"type": "string"}, "params": {"type": "object"}}, ["site", "path"]), t_get),
    # запись
    Tool("webmaster_recrawl",
         "Отправить страницы на переобход (после правки). Тратит суточную квоту (webmaster_recrawl_status) — "
         "только изменённые страницы, не весь сайт.",
         schema({"site": SITE, "urls": {**URLS, "maxItems": 20}}, ["site", "urls"]), t_recrawl, write=True),
    Tool("webmaster_add_sitemap", "Добавить карту сайта в Вебмастер (адрес sitemap.xml на этом сайте).",
         schema({"site": SITE, "url": {"type": "string"}}, ["site", "url"]), t_add_sitemap, write=True),
    Tool("webmaster_remove_sitemap", "Убрать добавленную нами карту сайта (sitemap_id из added_by_us).",
         schema({"site": SITE, "sitemap_id": {"type": "string"}}, ["site", "sitemap_id"]), t_remove_sitemap,
         write=True, destructive=True),
    Tool("webmaster_add_site",
         "Добавить сайт нового клиента в наш аккаунт. Только после согласия пользователя в чате. Возвращает "
         "host_id и код подтверждения (verification_uin) — дальше webmaster_verify_site.",
         schema({"url": {"type": "string", "description": "https://example.ru"}}, ["url"]), t_add_site, write=True),
    Tool("webmaster_verify_site",
         "Подтверждение прав на сайт. Без method — код и состояние. С method — запустить проверку, когда код уже "
         "на сайте: HTML_FILE (файл yandex_<код>.html в корне), META_TAG (<meta name=\"yandex-verification\" "
         "content=\"<код>\">), DNS (TXT «yandex-verification: <код>»).",
         schema({"site": SITE, "method": {"type": "string", "enum": ["HTML_FILE", "META_TAG", "DNS"]}}, ["site"]),
         t_verify_site, write=True),
    Tool("indexnow_submit",
         "Сообщить Яндексу (IndexNow) о новых или изменённых страницах — быстрее переобхода и без квоты Вебмастера. "
         "Нужен ключ: файл <key>.txt с этим ключом в корне сайта (выкладка — через vault do).",
         schema({"site": SITE, "urls": {**URLS, "maxItems": 10000}, "key": {"type": "string"},
                 "key_location": {"type": "string", "description": "Адрес файла ключа, если он не в корне"}},
                ["site", "urls", "key"]), t_indexnow, write=True),
]

SERVER = Server("yandex-webmaster", "1.1",
                "Яндекс Вебмастер. Сначала webmaster_sites. Запросы по дням — только за 14 дней. "
                "Новый сайт — только с согласия пользователя. Правила — скил yandex-webmaster-metrika.",
                TOOLS, TOKEN_VAR, NO_TOKEN, Webmaster, describe)

if __name__ == "__main__":
    SERVER.run()
