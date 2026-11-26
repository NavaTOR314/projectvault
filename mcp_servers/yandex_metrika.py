"""MCP-сервер Яндекс Метрики для нейросетей Базы.

Запуск (тот же токен, что у Вебмастера; в приложении нужны доступы metrika:read и metrika:write):
    vault run -g yandex -- python mcp_servers/yandex_metrika.py

Чтение — счётчики, цели, доступы, отчёты. Запись — цель, доступ к счётчику, новый счётчик.
Удаления нет. Ответы API отдаются как есть.
"""
from __future__ import annotations

import os
import re

from mcp_base import HttpError, Server, Tool, http_json, schema

API = os.environ.get("YANDEX_METRIKA_API", "https://api-metrika.yandex.net").rstrip("/")
TOKEN_VAR = "YANDEX_DATA_TOKEN"
NO_TOKEN = (f"Нет токена {TOKEN_VAR}. Сервер запускается через `vault run -g yandex -- …`; "
            "токен пользователь добавляет в сейф Базы сам (раздел «Агенты и MCP», запись yandex).")
HINTS = {
    "invalid_token": "токен недействителен или истёк — нужен новый в сейфе",
    "access_denied": "у токена нет прав на этот счётчик или действие — в приложении нужны metrika:read и "
                     "metrika:write (новый токен после добавления), а к счётчику клиента — доступ нашему логину",
    "quota_requests_by_uid": "исчерпан лимит запросов на логин — подождать",
    "quota_delegate_requests": "исчерпан лимит запросов — подождать",
}


def describe(e: HttpError) -> str:
    errs = e.body.get("errors") or []
    first = errs[0] if errs and isinstance(errs[0], dict) else {}
    code = first.get("error_type") or str(e.body.get("code") or f"HTTP {e.status}")
    msg = first.get("message") or e.body.get("message") or ""
    hint = HINTS.get(code, "")
    return f"Метрика ответила {e.status} {code}" + (f": {msg}" if msg else "") + (f" — {hint}" if hint else "")


class Metrika:
    def __init__(self, token: str):
        self.token = token

    def call(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
        return http_json(method, API + path, self.token, params, body)


def _counter(a: dict) -> int:
    c = a.get("counter")
    if not re.fullmatch(r"\d{4,12}", str(c or "")):
        raise ValueError("counter — номер счётчика (из metrika_counters)")
    return int(c)


DATE = {"type": "string", "description": "ГГГГ-ММ-ДД, а также today, yesterday, NdaysAgo"}
COUNTER = {"type": "integer", "description": "Номер счётчика"}


def t_counters(m: Metrika, a):
    res = m.call("GET", "/management/v1/counters", {"per_page": 1000, "search_string": a.get("search")})
    # Короткая выжимка: полный объект счётчика очень большой
    keep = ("id", "name", "site", "site2", "status", "permission", "owner_login", "code_status", "create_time")
    return {"rows": res.get("rows"),
            "counters": [{k: c.get(k) for k in keep if k in c} for c in res.get("counters", [])]}


def t_goals(m, a):
    return m.call("GET", f"/management/v1/counter/{_counter(a)}/goals")


def t_grants(m, a):
    return m.call("GET", f"/management/v1/counter/{_counter(a)}/grants")


def t_report(m, a):
    params = {"ids": _counter(a), "metrics": a.get("metrics") or "ym:s:visits,ym:s:users,ym:s:bounceRate,"
                                                                   "ym:s:avgVisitDurationSeconds",
              "dimensions": a.get("dimensions"), "date1": a.get("date1") or "30daysAgo",
              "date2": a.get("date2") or "yesterday", "filters": a.get("filters"), "sort": a.get("sort"),
              "limit": a.get("limit", 100), "attribution": a.get("attribution"),
              "accuracy": "full"}  # без семплирования, где можно; в ответе всё равно смотреть sampled
    res = m.call("GET", "/stat/v1/data", params)
    q = res.pop("query", None) or {}  # эхо запроса большое; оставляем только порядок метрик и группировок
    res = {"metrics": q.get("metrics"), "dimensions": q.get("dimensions"), **res}
    for k in ("min", "max", "contains_sensitive_data"):
        res.pop(k, None)
    return res


def t_create_goal(m, a):
    goal = a.get("goal")
    if not isinstance(goal, dict) or not goal.get("name") or not goal.get("type"):
        raise ValueError("goal — объект {name, type, conditions}, см. описание инструмента")
    return m.call("POST", f"/management/v1/counter/{_counter(a)}/goals", body={"goal": goal})


def t_add_grant(m, a):
    login, perm = (a.get("login") or "").strip(), a.get("perm", "view")
    if not re.fullmatch(r"[\w.@-]{2,64}", login):
        raise ValueError("login — логин Яндекса")
    return m.call("POST", f"/management/v1/counter/{_counter(a)}/grants",
                  body={"grant": {"user_login": login, "perm": perm, "comment": a.get("comment", "")}})


def t_create_counter(m, a):
    site, name = (a.get("site") or "").strip(), (a.get("name") or "").strip()
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", site.lower()):
        raise ValueError("site — домен без протокола: example.ru")
    return m.call("POST", "/management/v1/counters",
                  body={"counter": {"name": name or site, "site2": {"site": site}}})


TOOLS = [
    Tool("metrika_counters", "Счётчики Метрики, к которым есть доступ у нашего логина: номер, сайт, права.",
         schema({"search": {"type": "string", "description": "Фильтр по названию или сайту"}}), t_counters),
    Tool("metrika_goals", "Цели счётчика (номер, название, тип, условия).",
         schema({"counter": COUNTER}, ["counter"]), t_goals),
    Tool("metrika_grants", "Кто имеет доступ к счётчику и с какими правами.",
         schema({"counter": COUNTER}, ["counter"]), t_grants),
    Tool("metrika_report",
         "Отчёт Метрики (stat/v1/data). По умолчанию — визиты, посетители, отказы, время за 30 дней. "
         "Примеры: поисковый трафик — dimensions «ym:s:lastSearchEngine», filters «ym:s:lastTrafficSource=='organic'»; "
         "страницы входа — «ym:s:startURL»; цели — metrics «ym:s:goal<номер>reaches». Проверяйте sampled в ответе; "
         "визиты Метрики ≠ клики Вебмастера, это нормально.",
         schema({"counter": COUNTER, "metrics": {"type": "string", "description": "Через запятую, до 20"},
                 "dimensions": {"type": "string", "description": "Через запятую, до 10"},
                 "date1": DATE, "date2": DATE, "filters": {"type": "string"}, "sort": {"type": "string"},
                 "attribution": {"type": "string", "description": "last, cross_device_last_significant, "
                                                                  "cross_device_first, automatic"},
                 "limit": {"type": "integer", "minimum": 1, "maximum": 10000, "default": 100}}, ["counter"]),
         t_report),
    # запись
    Tool("metrika_create_goal",
         "Создать цель. goal — {name, type, conditions}. Примеры: заявка по JS-событию — "
         "{\"name\":\"Заявка\",\"type\":\"action\",\"conditions\":[{\"type\":\"exact\",\"url\":\"lead\"}]} "
         "(на сайте ym(<счётчик>,'reachGoal','lead')); посещение страницы — {\"name\":\"Спасибо\",\"type\":\"url\","
         "\"conditions\":[{\"type\":\"contain\",\"url\":\"/thanks/\"}]}.",
         schema({"counter": COUNTER, "goal": {"type": "object"}}, ["counter", "goal"]), t_create_goal, write=True),
    Tool("metrika_add_grant",
         "Дать логину Яндекса доступ к счётчику (perm: view — просмотр, edit — редактирование). "
         "Только с согласия пользователя.",
         schema({"counter": COUNTER, "login": {"type": "string"},
                 "perm": {"type": "string", "enum": ["view", "edit"], "default": "view"},
                 "comment": {"type": "string"}}, ["counter", "login"]), t_add_grant, write=True),
    Tool("metrika_create_counter",
         "Создать счётчик для сайта нового клиента. Только с согласия пользователя. Код счётчика ставится на сайт "
         "отдельно (правка сайта и выкладка через vault do).",
         schema({"site": {"type": "string", "description": "Домен: example.ru"}, "name": {"type": "string"}},
                ["site"]), t_create_counter, write=True),
]

SERVER = Server("yandex-metrika", "1.0",
                "Яндекс Метрика. Сначала metrika_counters. Цифры — только из ответа, sampled проверять. "
                "Новый счётчик и доступы — только с согласия пользователя.",
                TOOLS, TOKEN_VAR, NO_TOKEN, Metrika, describe)

if __name__ == "__main__":
    SERVER.run()
