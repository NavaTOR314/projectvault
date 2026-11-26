"""Проверка MCP-сервера Вебмастера на поддельном API (живые вызовы — отдельно, с токеном из сейфа).

Запуск: .venv\\Scripts\\python.exe tests\\test_webmaster_mcp.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

APP = Path(__file__).resolve().parent.parent
TOKEN = "test-token-1f2e3d"
FAILS: list[str] = []
SEEN: list[dict] = []  # запросы, которые получил поддельный API

HOSTS = [{"host_id": "http:molvageo.ru:80", "ascii_host_url": "http://molvageo.ru/", "verified": True,
          "main_mirror": {"host_id": "https:molvageo.ru:443"}},
         {"host_id": "https:molvageo.ru:443", "ascii_host_url": "https://molvageo.ru/", "verified": True},
         {"host_id": "https:new.example:443", "ascii_host_url": "https://new.example/", "verified": True}]


def check(cond, what):
    print(("  ok   " if cond else "  FAIL ") + what)
    if not cond:
        FAILS.append(what)


class FakeApi(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def route(self, method):
        u = urlsplit(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        SEEN.append({"method": method, "path": unquote(u.path), "query": parse_qs(u.query), "body": body,
                     "auth": self.headers.get("Authorization")})
        p = unquote(u.path)
        if p == "/indexnow":  # открытый протокол — без токена
            return self.reply(200, {})
        if self.headers.get("Authorization") != f"OAuth {TOKEN}":
            return self.reply(401, {"error_code": "INVALID_OAUTH_TOKEN"})
        m = "/v4/user/222/hosts/https:molvageo.ru:443/"
        if p == m + "recrawl/queue" and method == "POST":
            if body["url"].endswith("/full/"):
                return self.reply(429, {"error_code": "QUOTA_EXCEEDED", "daily_quota": 10})
            return self.reply(202, {"task_id": "t-1", "quota_remainder": 9})
        if p == m + "user-added-sitemaps" and method == "POST":
            return self.reply(201, {"sitemap_id": "abc-123"})
        if p == m + "user-added-sitemaps/abcdef12-3456" and method == "DELETE":
            self.send_response(204)
            self.end_headers()
            return
        if p == m + "verification":
            return self.reply(200, {"verification_uin": "u1", "verification_state": "VERIFIED"})
        if p == "/v4/user/222/hosts" and method == "POST":
            return self.reply(409, {"error_code": "HOST_ALREADY_ADDED"})
        if p == "/v4/user":
            return self.reply(200, {"user_id": 111})  # «неверный» — API попросит 222
        if p.startswith("/v4/user/111/"):
            return self.reply(403, {"error_code": "INVALID_USER_ID", "available_user_id": 222,
                                    "error_message": "Invalid user id. 222 should be used."})
        if p == "/v4/user/222/hosts":
            return self.reply(200, {"hosts": HOSTS})
        if p == "/v4/user/222/hosts/https:molvageo.ru:443/summary":
            return self.reply(200, {"sqi": 10, "searchable_pages_count": 20, "excluded_pages_count": 3})
        if p == "/v4/user/222/hosts/https:molvageo.ru:443/query-analytics/list":
            return self.reply(200, {"count": 0, "text_indicator_to_statistics": []})
        if p == "/v4/user/222/hosts/https:molvageo.ru:443/indexing/history":
            return self.reply(200, {"indicators": {}})
        if p == "/v4/user/222/hosts/https:molvageo.ru:443/diagnostics":  # форма — по живому ответу 26.11
            return self.reply(200, {"problems": {
                "NO_SITEMAPS": {"severity": "POSSIBLE_PROBLEM", "state": "PRESENT", "last_state_update": None},
                "THREATS": {"severity": "FATAL", "state": "ABSENT", "last_state_update": None}}})
        if p.endswith("/indexing/samples"):  # Вебмастер рвёт соединение без ответа (живой случай 26.11)
            self.close_connection = True
            return
        if p.startswith("/v4/user/222/hosts/https:new.example:443/"):
            return self.reply(404, {"error_code": "HOST_NOT_INDEXED", "host_id": "https:new.example:443"})
        return self.reply(404, {"error_code": "RESOURCE_NOT_FOUND"})

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_DELETE(self):
        self.route("DELETE")


class Client:
    def __init__(self, env):
        self.p = subprocess.Popen([sys.executable, str(APP / "mcp_servers" / "yandex_webmaster.py")], env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.n = 0

    def send(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.n += 1
            msg["id"] = self.n
        self.p.stdin.write(json.dumps(msg).encode() + b"\n")
        self.p.stdin.flush()
        return None if notify else json.loads(self.p.stdout.readline())

    def tool(self, name, **args):
        r = self.send("tools/call", {"name": name, "arguments": args})["result"]
        return r["content"][0]["text"], r["isError"]

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=5)
        return self.p.stdout.read() + self.p.stderr.read()


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeApi)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = dict(os.environ, YANDEX_WEBMASTER_API=f"http://127.0.0.1:{srv.server_port}", YANDEX_DATA_TOKEN=TOKEN,
               YANDEX_INDEXNOW_API=f"http://127.0.0.1:{srv.server_port}/indexnow")

    print("Протокол:")
    c = Client(env)
    r = c.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "test", "version": "0"}})["result"]
    check(r["protocolVersion"] == "2025-06-18" and "tools" in r["capabilities"], "initialize")
    c.send("notifications/initialized", notify=True)
    tools = c.send("tools/list")["result"]["tools"]
    names = {t["name"] for t in tools}
    check({"webmaster_sites", "webmaster_queries", "webmaster_search_events"} <= names, "инструменты объявлены")
    ro = {t["name"] for t in tools if t["annotations"]["readOnlyHint"]}
    check("webmaster_summary" in ro and "webmaster_recrawl" not in ro, "чтение и запись помечены")
    check([t["name"] for t in tools if t["annotations"]["destructiveHint"]] == ["webmaster_remove_sitemap"],
          "удаляет только webmaster_remove_sitemap; удаления сайта нет")
    check("error" in c.send("resources/list"), "неизвестный метод — ошибка JSON-RPC")

    print("Вызовы:")
    text, err = c.tool("webmaster_sites")
    check(not err and "https:molvageo.ru:443" in text, "список сайтов")
    check(any(s["path"] == "/v4/user/222/hosts" for s in SEEN), "INVALID_USER_ID → повтор с available_user_id")
    text, err = c.tool("webmaster_summary", site="molvageo.ru")
    check(not err and '"sqi": 10' in text, "домен → главное зеркало https, сводка")
    text, err = c.tool("webmaster_summary", site="https://www.molvageo.ru/page")
    check(not err and '"sqi": 10' in text, "адрес с www и путём → тот же сайт")
    text, err = c.tool("webmaster_queries", site="molvageo.ru", contains="отзыв")
    q = [s for s in SEEN if s["path"].endswith("query-analytics/list")][-1]
    check(not err and q["method"] == "POST" and q["body"]["limit"] == 500 and q["body"]["text_indicator"] == "QUERY",
          "мониторинг запросов: POST, limit 500 явно")
    check(q["body"]["filters"]["text_filters"][0] == {"text_indicator": "QUERY", "operation": "TEXT_CONTAINS",
                                                       "value": "отзыв"}, "фильтр по тексту")
    text, err = c.tool("webmaster_indexing_history", site="molvageo.ru", date_from="2026-11-01")
    q = [s for s in SEEN if s["path"].endswith("indexing/history")][-1]
    check(not err and q["query"]["date_from"] == ["2026-11-01"] and "date_to" not in q["query"],
          "история обхода: дата передана, пустые параметры не передаются")
    text, err = c.tool("webmaster_diagnostics", site="molvageo.ru")
    d = json.loads(text)
    check(not err and list(d["problems"]) == ["NO_SITEMAPS"] and d["absent_count"] == 1,
          "диагностика: только найденные проблемы")
    text, err = c.tool("webmaster_diagnostics", site="molvageo.ru", all=True)
    check(not err and len(json.loads(text)["problems"]) == 2, "диагностика all=true — все проверки")
    text, err = c.tool("webmaster_summary", site="new.example")
    check(err and "HOST_NOT_INDEXED" in text and "не поломка" in text, "ошибка API с подсказкой")
    text, err = c.tool("webmaster_summary", site="other.ru")
    check(err and "не найден" in text and "https:molvageo.ru:443" in text, "чужой сайт — список доступных")
    text, err = c.tool("webmaster_get", site="molvageo.ru", path="../../hosts")
    check(err and "path" in text, "webmaster_get не выходит за пределы сайта")
    text, err = c.tool("webmaster_get", site="molvageo.ru", path="indexing/samples")
    check(err and "оборвал" in text, "обрыв соединения — ошибка инструмента, не падение")
    text, err = c.tool("webmaster_sites")
    check(not err, "после обрыва сервер работает")

    print("Запись:")
    text, err = c.tool("webmaster_recrawl", site="molvageo.ru",
                       urls=["https://molvageo.ru/a/", "https://molvageo.ru/full/", "https://molvageo.ru/b/"])
    r = json.loads(text)["results"]
    check(not err and r[0]["task_id"] == "t-1" and "QUOTA_EXCEEDED" in r[1]["error"] and len(r) == 2,
          "переобход: заявка принята, на исчерпанной квоте — стоп")
    text, err = c.tool("webmaster_recrawl", site="molvageo.ru", urls=["https://evil.example/x"])
    check(err and "не с сайта" in text, "переобход чужого сайта не отправляется")
    text, err = c.tool("webmaster_add_sitemap", site="molvageo.ru", url="https://www.molvageo.ru/sitemap.xml")
    q = [s for s in SEEN if s["path"].endswith("user-added-sitemaps")][-1]
    check(not err and "abc-123" in text and q["body"] == {"url": "https://www.molvageo.ru/sitemap.xml"}, "карта добавлена")
    text, err = c.tool("webmaster_remove_sitemap", site="molvageo.ru", sitemap_id="abcdef12-3456")
    check(not err and "removed" in text, "карта убрана")
    text, err = c.tool("webmaster_add_site", url="https://molvageo.ru")
    check(not err and '"already_added": true' in text and "u1" in text, "уже добавленный сайт — host_id и код")
    text, err = c.tool("webmaster_add_site", url="molvageo.ru/page")
    check(err and "https://" in text, "адрес нового сайта проверяется")
    text, err = c.tool("webmaster_verify_site", site="molvageo.ru", method="HTML_FILE")
    q = SEEN[-1]
    check(not err and q["method"] == "POST" and q["query"]["verification_type"] == ["HTML_FILE"], "запуск подтверждения")
    text, err = c.tool("indexnow_submit", site="molvageo.ru", urls=["https://molvageo.ru/a/"], key="abcdef123456")
    q = SEEN[-1]
    check(not err and q["path"] == "/indexnow" and q["auth"] is None
          and q["body"] == {"host": "molvageo.ru", "key": "abcdef123456", "urlList": ["https://molvageo.ru/a/"]},
          "IndexNow: тело по протоколу, наш токен не уходит")
    text, err = c.tool("no_such")
    check(err, "неизвестный инструмент")
    rest = c.close()
    check(TOKEN.encode() not in rest, "токен не выводится")
    check(all(s["auth"] == f"OAuth {TOKEN}" for s in SEEN if s["path"] != "/indexnow"),
          "заголовок Authorization: OAuth <токен>")

    print("Без токена:")
    env.pop("YANDEX_DATA_TOKEN")
    n = len(SEEN)
    c = Client(env)
    c.send("initialize", {"protocolVersion": "2024-11-05"})
    text, err = c.tool("webmaster_sites")
    check(err and "vault run" in text and len(SEEN) == n, "без токена — подсказка, API не вызывается")
    c.close()
    srv.shutdown()


try:
    main()
finally:
    print()
    print("ВСЁ ПРОШЛО" if not FAILS else f"ОШИБКИ: {len(FAILS)}")
    sys.exit(1 if FAILS else 0)
