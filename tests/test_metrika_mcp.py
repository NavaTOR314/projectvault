"""Проверка MCP-сервера Метрики на поддельном API (живые вызовы — отдельно, с токеном из сейфа).

Запуск: .venv\\Scripts\\python.exe tests\\test_metrika_mcp.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

APP = Path(__file__).resolve().parent.parent
TOKEN = "test-token-9a8b"
FAILS: list[str] = []
SEEN: list[dict] = []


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
        SEEN.append({"method": method, "path": u.path, "query": parse_qs(u.query), "body": body})
        if self.headers.get("Authorization") != f"OAuth {TOKEN}":
            return self.reply(403, {"errors": [{"error_type": "invalid_token", "message": "Invalid oauth_token"}],
                                    "code": 403, "message": "Invalid oauth_token"})
        if u.path == "/management/v1/counters" and method == "GET":  # форма — по живому ответу 26.11
            return self.reply(200, {"rows": 1, "counters": [{
                "id": 114242785, "name": "molvageo", "site": "molvageo.ru", "status": "Active", "permission": "own",
                "code_options": {"big": "лишнее"}, "webvisor": {"x": 1}}]})
        if u.path == "/stat/v1/data":
            return self.reply(200, {"query": {"metrics": ["ym:s:visits"], "dimensions": [], "ids": [1]},
                                    "data": [{"dimensions": [], "metrics": [7.0]}], "sampled": False,
                                    "totals": [7.0], "min": [7.0], "max": [7.0]})
        if u.path == "/management/v1/counter/114242785/goals" and method == "POST":
            return self.reply(200, {"goal": {"id": 1, **body["goal"]}})
        if u.path == "/management/v1/counter/999999/goals":
            return self.reply(403, {"errors": [{"error_type": "access_denied", "message": "Access is denied"}],
                                    "code": 403})
        return self.reply(404, {"errors": [{"error_type": "not_found", "message": "нет"}], "code": 404})

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")


class Client:
    def __init__(self, env):
        self.p = subprocess.Popen([sys.executable, str(APP / "mcp_servers" / "yandex_metrika.py")], env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.n = 0

    def send(self, method, params=None):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method,
                                       "params": params or {}}).encode() + b"\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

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
    env = dict(os.environ, YANDEX_METRIKA_API=f"http://127.0.0.1:{srv.server_port}", YANDEX_DATA_TOKEN=TOKEN)
    c = Client(env)
    r = c.send("initialize", {"protocolVersion": "2025-06-18"})["result"]
    check(r["serverInfo"]["name"] == "yandex-metrika", "initialize")
    tools = {t["name"]: t for t in c.send("tools/list")["result"]["tools"]}
    check(tools["metrika_report"]["annotations"]["readOnlyHint"]
          and not tools["metrika_create_goal"]["annotations"]["readOnlyHint"]
          and not any(t["annotations"]["destructiveHint"] for t in tools.values()), "чтение и запись помечены, удалений нет")

    text, err = c.tool("metrika_counters")
    check(not err and "114242785" in text and "code_options" not in text, "счётчики — короткая выжимка")
    text, err = c.tool("metrika_report", counter=114242785)
    q = SEEN[-1]["query"]
    d = json.loads(text)
    check(not err and q["accuracy"] == ["full"] and q["date1"] == ["30daysAgo"] and "ym:s:visits" in q["metrics"][0],
          "отчёт: значения по умолчанию, accuracy=full")
    check(d["metrics"] == ["ym:s:visits"] and "min" not in d and "query" not in d, "отчёт: имена метрик, без лишнего")
    text, err = c.tool("metrika_create_goal", counter=114242785,
                       goal={"name": "Заявка", "type": "action", "conditions": [{"type": "exact", "url": "lead"}]})
    check(not err and SEEN[-1]["body"]["goal"]["name"] == "Заявка", "цель создаётся")
    text, err = c.tool("metrika_create_goal", counter=114242785, goal={"name": "x"})
    check(err and "goal" in text, "неполная цель не отправляется")
    text, err = c.tool("metrika_goals", counter=999999)
    check(err and "access_denied" in text and "metrika:write" in text, "ошибка Метрики с подсказкой")
    text, err = c.tool("metrika_goals", counter="abc")
    check(err and "counter" in text, "номер счётчика проверяется")
    check(TOKEN.encode() not in c.close(), "токен не выводится")
    srv.shutdown()


try:
    main()
finally:
    print()
    print("ВСЁ ПРОШЛО" if not FAILS else f"ОШИБКИ: {len(FAILS)}")
    sys.exit(1 if FAILS else 0)
