"""Общая основа MCP-серверов Базы: протокол по stdio, инструменты, HTTP с OAuth-токеном.

Каждый сервер (Вебмастер, Метрика…) описывает только свои инструменты и разбор ошибок своего API.
Без сторонних библиотек. Токен приходит в переменной окружения через `vault run` и никуда не выводится.
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"]


class HttpError(Exception):
    """Ответ API с кодом 4xx/5xx; body — разобранный JSON (или {})."""

    def __init__(self, status: int, body: dict):
        self.status, self.body = status, body
        super().__init__(f"HTTP {status}")


def http_json(method: str, url: str, token: str, params: dict | None = None, body: dict | None = None,
              timeout: float = 60) -> dict:
    """Запрос с заголовком «Authorization: OAuth <токен>». Пустые параметры не передаются;
    при обрыве соединения без ответа — один повтор."""
    if params:
        q = {k: v for k, v in params.items() if v not in (None, "", [])}
        if q:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(q, doseq=True)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if token:  # без токена — для открытых протоколов (IndexNow): наш токен чужим адресам не отдаём
        req.add_header("Authorization", f"OAuth {token}")
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=UTF-8")
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                try:
                    return json.loads(raw) if raw.strip() else {}
                except ValueError:
                    return {"status": r.status, "text": raw.decode("utf-8", "replace")[:2000]}
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read() or b"{}")
            except ValueError:
                err = {}
            raise HttpError(e.code, err if isinstance(err, dict) else {}) from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"сервис недоступен: {e.reason}") from None
        except (OSError, http.client.HTTPException) as e:  # RemoteDisconnected и т.п.
            if attempt == 2:
                raise RuntimeError(f"сервис оборвал соединение: {e!r}") from None
    raise RuntimeError("недостижимо")


def schema(props: dict, required: list | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict
    fn: Callable  # fn(client, args) -> объект, который уйдёт ответом в JSON
    write: bool = False        # меняет что-то во внешней системе
    destructive: bool = False  # удаляет

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "inputSchema": self.input_schema,
                "annotations": {"readOnlyHint": not self.write, "destructiveHint": self.destructive,
                                "openWorldHint": True}}


class Server:
    def __init__(self, name: str, version: str, instructions: str, tools: list[Tool], token_var: str,
                 no_token: str, make_client: Callable[[str], object], describe: Callable[[HttpError], str]):
        self.name, self.version, self.instructions = name, version, instructions
        self.tools = {t.name: t for t in tools}
        self.token_var, self.no_token = token_var, no_token
        self.make_client, self.describe = make_client, describe
        self.client = None

    def call(self, name: str, args: dict) -> tuple[str, bool]:
        tool = self.tools.get(name)
        if tool is None:
            return f"нет такого инструмента: {name}", True
        if self.client is None:
            return self.no_token, True
        try:
            res = tool.fn(self.client, args or {})
        except HttpError as e:
            return self.describe(e), True
        except (ValueError, RuntimeError) as e:
            return str(e), True
        except Exception as e:  # сервер не должен падать из-за одного вызова
            return f"сбой инструмента: {e!r}", True
        return json.dumps(res, ensure_ascii=False, indent=1), False

    def handle(self, msg: dict) -> dict | None:
        mid, method = msg.get("id"), msg.get("method", "")
        if mid is None:  # уведомление — без ответа
            return None
        if method == "initialize":
            asked = (msg.get("params") or {}).get("protocolVersion")
            result = {"protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": self.name, "version": self.version},
                      "instructions": self.instructions}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [t.spec() for t in self.tools.values()]}
        elif method == "tools/call":
            p = msg.get("params") or {}
            text, err = self.call(p.get("name", ""), p.get("arguments") or {})
            result = {"content": [{"type": "text", "text": text}], "isError": err}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"неизвестный метод {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def run(self):
        sys.stdin.reconfigure(encoding="utf-8")
        token = os.environ.get(self.token_var, "").strip()
        self.client = self.make_client(token) if token else None
        if self.client is None:
            print(self.no_token, file=sys.stderr, flush=True)
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "не JSON"}}
            else:
                reply = self.handle(msg) if isinstance(msg, dict) else None
            if reply is not None:
                sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n")
                sys.stdout.buffer.flush()
