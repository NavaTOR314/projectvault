"""ProjectVault — локальный сервер: веб-интерфейс + API для команды vault.

Слушает только 127.0.0.1. Пока сейф не разблокирован мастер-паролем в браузере,
никто (включая Claude) не может получить секреты.
"""
from __future__ import annotations

import base64
import http.cookies
import json
import os
import secrets
import shutil
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import station_api
import vault_core as core

STATIC = core.APP_DIR / "ui"
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
SESSION_TTL = 12 * 3600


class Vault:
    """Состояние сейфа в памяти процесса сервера."""

    def __init__(self):
        self.file = core.VaultFile()
        self.lock = threading.RLock()
        self.key: bytes | None = None
        self.kdf: dict | None = None
        self.data: dict | None = None
        self.sessions: dict[str, float] = {}
        self.last_activity = time.time()
        self.cli_token = secrets.token_urlsafe(32)
        self.audit_path = core.data_dir() / "audit.jsonl"

    # --- состояние
    @property
    def unlocked(self) -> bool:
        return self.data is not None

    def touch(self):
        self.last_activity = time.time()

    def do_lock(self):
        with self.lock:
            self.key = self.kdf = self.data = None
            self.sessions.clear()

    def save(self):
        self.file.save(self.data, self.key, self.kdf)

    def new_session(self) -> str:
        sid = secrets.token_urlsafe(32)
        self.sessions[sid] = time.time() + SESSION_TTL
        return sid

    def session_ok(self, sid: str | None) -> bool:
        exp = self.sessions.get(sid or "")
        return bool(exp and exp > time.time() and self.unlocked)

    # --- журнал
    def audit(self, action: str, group: str = "", detail: str = "", source: str = "ui"):
        rec = {"at": core.now_iso(), "action": action, "group": group, "detail": detail[:500],
               "source": source}
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def read_audit(self, limit: int = 500) -> list[dict]:
        try:
            lines = self.audit_path.read_text("utf-8").splitlines()[-limit:]
        except OSError:
            return []
        out = []
        for line in reversed(lines):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out

    # --- поиск
    def group(self, *, gid: str | None = None, name: str | None = None) -> dict:
        for g in self.data["groups"]:
            if (gid and g["id"] == gid) or (name and g["name"] == name):
                return g
        raise ApiError(404, f"Не найдено: {name or gid}")

    @staticmethod
    def secret(group: dict, sid: str) -> dict:
        for s in group["secrets"]:
            if s["id"] == sid:
                return s
        raise ApiError(404, "Секрет не найден")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


V = Vault()


# ---------------------------------------------------------------- представления

def secret_meta(s: dict, include_visible: bool = True) -> dict:
    fields = []
    for f in core.type_fields(s["type"]):
        val = s["values"].get(f["key"])
        hidden = core.field_is_hidden(s, f)
        item = {"key": f["key"], "label": f["label"], "env": s["name"] + f["env"],
                "set": bool(val), "hidden": hidden, "kind": f["kind"]}
        if include_visible and not hidden and val:
            item["value"] = val
        fields.append(item)
    return {"id": s["id"], "name": s["name"], "type": s["type"],
            "type_label": core.TYPES[s["type"]]["label"], "hide_all": s.get("hide_all", False),
            "note": s.get("note", ""), "created": s.get("created"), "updated": s.get("updated"),
            "revoked": s.get("revoked", False), "history": len(s.get("history", [])),
            "fields": fields}


def group_meta(g: dict) -> dict:
    return {k: g.get(k) for k in ("id", "name", "section", "title", "description", "folder",
                                  "status", "created", "closed_at")} | {
        "secrets": [secret_meta(s) for s in g["secrets"]]}


def validate_values(type_name: str, values: dict, existing: dict | None) -> dict:
    out = dict(existing or {})
    for f in core.type_fields(type_name):
        if f["key"] not in values:
            continue
        v = values[f["key"]]
        if v is None:
            continue
        if not isinstance(v, str):
            raise ApiError(400, "Неверное значение поля")
        if f["kind"] == "file" and v:
            try:
                base64.b64decode(v, validate=True)
            except ValueError as exc:
                raise ApiError(400, "Файл повреждён") from exc
        if v == "" and f["secret"] and existing is not None:
            continue  # пустое секретное поле при редактировании = не менять
        out[f["key"]] = v.strip() if f["kind"] == "text" else v
    for f in core.type_fields(type_name):
        if not f.get("optional") and not out.get(f["key"]) and not f.get("default"):
            raise ApiError(400, f"Заполните поле «{f['label']}»")
        if not out.get(f["key"]) and f.get("default"):
            out[f["key"]] = f["default"]
    return out


# ---------------------------------------------------------------- API: интерфейс

def ui_api(path: str, body: dict, handler: "Handler") -> dict:
    if path == "/api/state":
        initialized = V.file.exists()
        return {"initialized": initialized, "unlocked": V.unlocked,
                "authed": V.session_ok(handler.cookie()),
                "types": core.TYPES, "sections": core.SECTIONS, "statuses": core.STATUSES,
                "data_dir": str(core.data_dir()),
                "legacy": [] if initialized else core.legacy_vaults()}

    if path == "/api/setup":
        legacy = core.legacy_vaults()
        if legacy:
            raise ApiError(409, "Новый сейф не создаю: найден существующий — " + "; ".join(legacy)
                           + ". Скопируйте его в " + str(core.data_dir()) + " и обновите страницу.")
        pw = body.get("password", "")
        if len(pw) < 10:
            raise ApiError(400, "Мастер-пароль должен быть не короче 10 символов")
        with V.lock:
            V.key, V.kdf, V.data = V.file.create(pw)
        handler.set_cookie(V.new_session())
        V.audit("setup")
        return {"ok": True}

    if path == "/api/unlock":
        pw = body.get("password", "")
        with V.lock:
            try:
                if V.unlocked:
                    if not V.file.check_password(pw, V.key):
                        raise core.WrongPassword()
                else:
                    V.key, V.kdf, V.data = V.file.unlock(pw)
            except core.WrongPassword:
                time.sleep(1.0)
                V.audit("unlock_failed")
                raise ApiError(403, "Неверный мастер-пароль")
        handler.set_cookie(V.new_session())
        V.audit("unlock")
        return {"ok": True}

    # дальше — только с сессией
    if not V.session_ok(handler.cookie()):
        raise ApiError(401, "Сейф заблокирован")
    V.touch()

    if path.startswith("/api/station/"):  # База: файлы и запуск — без блокировки сейфа (команды vault сами ходят в сервер)
        with V.lock:
            groups = {g["name"]: {"id": g["id"], "title": g["title"], "section": g["section"], "status": g["status"],
                                  "folder": g.get("folder", ""), "secrets": [s["name"] for s in g["secrets"]]}
                      for g in V.data["groups"]}
        return station_api.handle(path, body, ApiError, groups)

    with V.lock:
        d = V.data
        if path == "/api/lock":
            V.audit("lock")
            V.do_lock()
            return {"ok": True}

        if path == "/api/groups":
            return {"groups": [group_meta(g) for g in d["groups"]], "settings": d["settings"]}

        if path == "/api/group/save":
            name = (body.get("name") or "").strip().lower()
            if not core.GROUP_RE.match(name):
                raise ApiError(400, "Код: латиница в нижнем регистре, цифры, «-» и «_» (например client-acme)")
            section = body.get("section", "project")
            if section not in core.SECTIONS:
                raise ApiError(400, "Неизвестный раздел")
            status = body.get("status", "active")
            if status not in core.STATUSES:
                raise ApiError(400, "Неизвестный статус")
            gid = body.get("id")
            for other in d["groups"]:
                if other["name"] == name and other["id"] != gid:
                    raise ApiError(400, f"Код «{name}» уже занят")
            if gid:
                g = V.group(gid=gid)
            else:
                g = {"id": core.new_id(), "created": core.now_iso(), "secrets": [], "closed_at": None}
                d["groups"].append(g)
            if status == "closed" and g.get("status") != "closed":
                g["closed_at"] = core.now_iso()
            if status != "closed":
                g["closed_at"] = None
            g.update(name=name, section=section, status=status,
                     title=(body.get("title") or name).strip(),
                     description=(body.get("description") or "").strip(),
                     folder=(body.get("folder") or "").strip())
            V.save()
            V.audit("group_save", name)
            return {"group": group_meta(g)}

        if path == "/api/group/delete":
            g = V.group(gid=body.get("id"))
            d["groups"].remove(g)
            V.save()
            V.audit("group_delete", g["name"])
            return {"ok": True}

        if path == "/api/secret/save":
            g = V.group(gid=body.get("group_id"))
            name = (body.get("name") or "").strip().upper()
            if not core.NAME_RE.match(name):
                raise ApiError(400, "Название: латиница A-Z, цифры и «_», начинается с буквы (например STRIPE_KEY)")
            type_name = body.get("type")
            if type_name not in core.TYPES:
                raise ApiError(400, "Выберите тип")
            sid = body.get("id")
            s = V.secret(g, sid) if sid else None
            for other in g["secrets"]:
                if other["name"] == name and (s is None or other["id"] != s["id"]):
                    raise ApiError(400, f"Секрет {name} уже есть в этом проекте")
            if s and s["type"] != type_name:
                existing = None
            else:
                existing = s["values"] if s else None
            values = validate_values(type_name, body.get("values") or {}, existing)
            if s is None:
                s = {"id": core.new_id(), "created": core.now_iso(), "history": []}
                g["secrets"].append(s)
                action = "secret_add"
            else:
                if values != s["values"]:
                    s.setdefault("history", []).insert(0, {"at": s.get("updated"), "type": s["type"],
                                                           "values": s["values"]})
                    del s["history"][10:]
                action = "secret_edit"
            s.update(name=name, type=type_name, values=values, hide_all=bool(body.get("hide_all")),
                     note=(body.get("note") or "").strip(), updated=core.now_iso())
            V.save()
            V.audit(action, g["name"], name)
            return {"secret": secret_meta(s)}

        if path == "/api/secret/delete":
            g = V.group(gid=body.get("group_id"))
            s = V.secret(g, body.get("id"))
            g["secrets"].remove(s)
            V.save()
            V.audit("secret_delete", g["name"], s["name"])
            return {"ok": True}

        if path == "/api/secret/reveal":
            g = V.group(gid=body.get("group_id"))
            s = V.secret(g, body.get("id"))
            V.audit("secret_reveal", g["name"], s["name"])
            return {"values": s["values"]}

        if path == "/api/secret/history":
            g = V.group(gid=body.get("group_id"))
            s = V.secret(g, body.get("id"))
            return {"history": [{"index": i, "at": h.get("at")} for i, h in enumerate(s.get("history", []))]}

        if path == "/api/secret/restore":
            g = V.group(gid=body.get("group_id"))
            s = V.secret(g, body.get("id"))
            hist = s.get("history", [])
            i = int(body.get("index", -1))
            if not 0 <= i < len(hist):
                raise ApiError(400, "Нет такой версии")
            old = hist.pop(i)
            hist.insert(0, {"at": s.get("updated"), "type": s["type"], "values": s["values"]})
            s.update(type=old.get("type", s["type"]), values=old["values"], updated=core.now_iso())
            V.save()
            V.audit("secret_restore", g["name"], s["name"])
            return {"secret": secret_meta(s)}

        if path == "/api/secret/revoked":
            g = V.group(gid=body.get("group_id"))
            s = V.secret(g, body.get("id"))
            s["revoked"] = bool(body.get("revoked"))
            V.save()
            V.audit("secret_revoked" if s["revoked"] else "secret_unrevoked", g["name"], s["name"])
            return {"secret": secret_meta(s)}

        if path == "/api/audit":
            return {"items": V.read_audit()}

        if path == "/api/settings":
            m = int(body.get("autolock_min", 240))
            if not 5 <= m <= 24 * 60:
                raise ApiError(400, "Автоблокировка: от 5 минут до 24 часов")
            d["settings"]["autolock_min"] = m
            V.save()
            return {"settings": d["settings"]}

        if path == "/api/password":
            if not V.file.check_password(body.get("old", ""), V.key):
                raise ApiError(403, "Текущий мастер-пароль неверен")
            new = body.get("new", "")
            if len(new) < 10:
                raise ApiError(400, "Новый пароль должен быть не короче 10 символов")
            salt = secrets.token_bytes(16)
            V.kdf = {"name": "scrypt", "n": core.KDF_N, "r": core.KDF_R, "p": core.KDF_P,
                     "salt": base64.b64encode(salt).decode()}
            V.key = core.derive_key(new, salt)
            V.save()
            V.audit("password_change")
            return {"ok": True}

    raise ApiError(404, "Неизвестный запрос")


# ---------------------------------------------------------------- API: команда vault

def require_unlocked():
    if not V.unlocked:
        raise ApiError(423, f"Сейф заблокирован. Откройте http://127.0.0.1:{core.PORT} и введите мастер-пароль.")


def cli_api(path: str, body: dict, query: dict) -> dict:
    if path == "/api/cli/status":
        return {"unlocked": V.unlocked, "url": f"http://127.0.0.1:{core.PORT}",
                "initialized": V.file.exists(), "code": CODE}
    require_unlocked()
    V.touch()
    if path == "/api/cli/doctor":  # долгий поиск по диску — без блокировки сейфа
        return doctor(body)
    with V.lock:
        d = V.data
        if path == "/api/cli/list":
            name = (query.get("group") or [None])[0]
            groups = [V.group(name=name)] if name else d["groups"]
            out = []
            for g in groups:
                m = group_meta(g)
                if not name:
                    m["secrets"] = [{"name": s["name"], "type": s["type"]} for s in g["secrets"]]
                out.append(m)
            return {"groups": out}

        if path == "/api/cli/secrets":
            g = V.group(name=body.get("group"))
            if g["status"] == "closed":
                raise ApiError(403, f"Проект «{g['name']}» закрыт — его доступы не выдаются.")
            only = body.get("only") or None
            secs = [s for s in g["secrets"] if not only or s["name"] in only]
            V.audit(body.get("action", "use"), g["name"], body.get("detail", ""), source="cli")
            return {"group": {k: g.get(k) for k in ("name", "folder", "status")},
                    "secrets": [{"name": s["name"], "type": s["type"], "values": s["values"],
                                 "hide_all": s.get("hide_all", False)} for s in secs]}

        if path == "/api/cli/set-field":
            g = V.group(name=body.get("group"))
            if g["status"] == "closed":
                raise ApiError(403, "Проект закрыт")
            name = (body.get("name") or "").upper()
            if not core.NAME_RE.match(name):
                raise ApiError(400, "Неверное название секрета")
            s = next((x for x in g["secrets"] if x["name"] == name), None)
            if s is None:
                if not body.get("create"):
                    raise ApiError(404, f"Секрета {name} нет в «{g['name']}»")
                type_name = body.get("type", "token")
                if type_name not in core.TYPES:
                    raise ApiError(400, "Неизвестный тип")
                s = {"id": core.new_id(), "name": name, "type": type_name, "values": {},
                     "created": core.now_iso(), "history": [], "hide_all": False,
                     "note": "Создан командой vault gen"}
                g["secrets"].append(s)
            field = body.get("field") or next(
                f["key"] for f in core.type_fields(s["type"]) if f["secret"] and f["kind"] != "file")
            fdef = next((f for f in core.type_fields(s["type"]) if f["key"] == field), None)
            if not fdef:
                raise ApiError(400, f"У типа {s['type']} нет поля {field}")
            if s["values"]:
                s.setdefault("history", []).insert(0, {"at": s.get("updated"), "type": s["type"],
                                                       "values": dict(s["values"])})
                del s["history"][10:]
            s["values"][field] = body.get("value", "")
            s["updated"] = core.now_iso()
            s["revoked"] = False
            V.save()
            V.audit("secret_generated", g["name"], f"{name}.{field}", source="cli")
            return {"ok": True}

        if path == "/api/cli/ensure-group":
            name = (body.get("group") or "").strip().lower()
            if not core.GROUP_RE.match(name):
                raise ApiError(400, "Код проекта: латиница в нижнем регистре, цифры, «-», «_»")
            try:
                g = V.group(name=name)
                created = False
            except ApiError:
                section = body.get("section", "project")
                if section not in core.SECTIONS:
                    raise ApiError(400, "Раздел: project, agent или personal")
                g = {"id": core.new_id(), "name": name, "title": body.get("title") or name,
                     "section": section, "status": "active", "description": "",
                     "folder": "", "created": core.now_iso(), "closed_at": None, "secrets": []}
                d["groups"].append(g)
                created = True
            if body.get("folder"):
                g["folder"] = body["folder"]
            V.save()
            V.audit("group_link" if not created else "group_create", name, body.get("folder", ""), source="cli")
            return {"group": group_meta(g), "created": created}

        if path == "/api/cli/scan":
            known = []
            for g in d["groups"]:
                for s in g["secrets"]:
                    for f in core.type_fields(s["type"]):
                        v = s["values"].get(f["key"])
                        if not v or not core.field_is_hidden(s, f):
                            continue
                        if f["kind"] == "file":
                            try:
                                txt = base64.b64decode(v).decode("utf-8")
                            except (ValueError, UnicodeDecodeError):
                                continue
                            for line in txt.splitlines():
                                # строки-рамки «-----BEGIN … KEY-----» одинаковы у всех ключей — это не секрет
                                if len(line.strip()) >= 16 and not line.strip().startswith("-----"):
                                    known.append((f"{g['name']}/{s['name']}", line.strip()))
                        elif len(v) >= 6:
                            known.append((f"{g['name']}/{s['name']}{f['env']}", v))
            result = {}
            for fname, text in (body.get("files") or {}).items():
                found = core.scan_text(text, known)
                if found:
                    result[fname] = found
            return {"findings": result}

        if path == "/api/cli/backup":
            dest = Path(body.get("dest") or "")
            if not dest.is_absolute() or not dest.parent.exists():
                raise ApiError(400, "Укажите существующую папку полным путём")
            dest.mkdir(exist_ok=True)
            target = dest / f"projectvault-{core.now_iso()[:10]}.enc"
            shutil.copy2(V.file.path, target)
            ok = _decrypts(target)
            V.audit("backup", "", str(target), source="cli")
            return {"path": str(target), "verified": ok}

        if path == "/api/cli/audit":
            V.audit(body.get("action", "cli"), body.get("group", ""), body.get("detail", ""), source="cli")
            return {"ok": True}

    raise ApiError(404, "Неизвестный запрос")


# ---------------------------------------------------------------- проверка надёжности

def _decrypts(path: Path) -> bool | None:
    """True — копия расшифровывается текущим ключом; None — зашифрована другим (старым) паролем."""
    try:
        header = json.loads(path.read_text("utf-8"))
        if header["kdf"] != V.kdf:
            return None
        core.VaultFile.decrypt(header, V.key)
        return True
    except Exception:  # noqa: BLE001
        return False


def _known_patterns() -> list[tuple[str, list[bytes]]]:
    """Скрытые значения всех доступов во всех вариантах записи (как при маскировании)."""
    out = []
    for g in V.data["groups"]:
        for s in g["secrets"]:
            for f in core.type_fields(s["type"]):
                v = s["values"].get(f["key"])
                if not v or not core.field_is_hidden(s, f):
                    continue
                raw = base64.b64decode(v) if f["kind"] == "file" else v.encode("utf-8")
                if len(raw.strip()) < 6:
                    continue
                pats = [p for p in core.mask_patterns([raw]) if len(p) >= 6]
                out.append((f"{g['name']}/{s['name']}{f['env']}", pats))
    return out


SCAN_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "vendor", "AppData", "$Recycle.Bin"}


def _scan_tree(root: Path, patterns, deadline: float, protected: set[str], limit_mb: int = 20):
    found, files = [], 0
    if not root.exists():
        return found, files, False
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SCAN_SKIP_DIRS]
        for name in filenames:
            if time.time() > deadline:
                return found, files, True
            p = Path(dirpath) / name
            try:
                if p.stat().st_size > limit_mb * 1024 * 1024:
                    continue
                data = p.read_bytes()
            except OSError:
                continue
            files += 1
            for label, pats in patterns:
                if any(pt in data for pt in pats):
                    expected = os.path.normcase(str(p.resolve())) in protected
                    found.append({"path": str(p), "secret": label, "expected": expected})
                    break
    return found, files, False


def doctor(body: dict) -> dict:
    with V.lock:
        report, patterns = _doctor_vault()
    return _doctor_disk(body, report, patterns)


def _doctor_vault() -> tuple[dict, list]:
    report: dict = {}
    vf = V.file.path
    report["vault"] = {"path": str(vf), "size": vf.stat().st_size,
                       "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(vf.stat().st_mtime)),
                       "groups": len(V.data["groups"]),
                       "secrets": sum(len(g["secrets"]) for g in V.data["groups"])}
    backups = sorted(V.file.backup_dir.glob("vault-*.enc"))
    bak = vf.with_suffix(".enc.bak")
    report["backups"] = [{"name": b.name, "ok": _decrypts(b)} for b in ([bak] if bak.exists() else []) + backups[-5:]]
    report["backups_total"] = len(backups)
    patterns = _known_patterns()
    report["secrets_checked"] = len(patterns)

    # журнал
    try:
        audit = V.audit_path.read_bytes()
    except OSError:
        audit = b""
    report["audit_leaks"] = [lbl for lbl, pats in patterns if any(p in audit for p in pats)]

    # временные файлы с ключами
    tmp = core.data_dir() / "tmp"
    report["tmp_leftovers"] = sum(1 for _ in tmp.rglob("*") if _.is_file()) if tmp.exists() else 0
    return report, patterns


def _doctor_disk(body: dict, report: dict, patterns: list) -> dict:
    home = Path.home()
    # поиск значений на диске: история чатов Claude и типичные папки
    protected = {os.path.normcase(i["path"]) for i in core.load_protected()}
    roots = [("История чатов Claude", home / ".claude" / "projects"),
             ("Рабочий стол", Path(os.path.expandvars(r"%USERPROFILE%\Desktop"))),
             ("Загрузки", home / "Downloads"), ("Документы", home / "Documents"),
             ("Проекты", Path(r"C:\Projects"))]
    for extra in body.get("extra_roots") or []:
        roots.append(("Доп. папка", Path(extra)))
    deadline = time.time() + float(body.get("time_limit", 90))
    scans = []
    for label, root in roots:
        found, n, cut = _scan_tree(root, patterns, deadline, protected)
        scans.append({"where": label, "root": str(root), "files": n, "found": found, "cut": cut,
                      "exists": root.exists()})
    report["scans"] = scans
    V.audit("doctor", "", f"проверено доступов: {len(patterns)}", source="cli")
    return report


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "ProjectVault"
    _new_cookie: str | None = None

    def log_message(self, fmt, *args):  # без логов в консоль
        pass

    def allowed_host(self) -> bool:
        return self.headers.get("Host", "") in (f"127.0.0.1:{core.PORT}", f"localhost:{core.PORT}")

    def cookie(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        c = http.cookies.SimpleCookie()
        try:
            c.load(raw)
        except http.cookies.CookieError:
            return None
        m = c.get("pv_session")
        return m.value if m else None

    def set_cookie(self, sid: str):
        self._new_cookie = sid

    def send_json(self, status: int, obj: dict):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.common_headers()
        if self._new_cookie:
            self.send_header("Set-Cookie", f"pv_session={self._new_cookie}; HttpOnly; SameSite=Strict; Path=/")
        self.end_headers()
        self.wfile.write(raw)

    def common_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")

    def do_GET(self):
        if not self.allowed_host():
            return self.send_error(403)
        url = urlparse(self.path)
        if url.path.startswith("/api/"):
            return self.dispatch(url, {})
        name = "index.html" if url.path in ("/", "/index.html") else url.path.lstrip("/")
        f = (STATIC / name).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file():
            return self.send_error(404)
        raw = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(f.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(raw)))
        self.common_headers()
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        if not self.allowed_host():
            return self.send_error(403)
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{core.PORT}", f"http://localhost:{core.PORT}"):
            return self.send_error(403)
        if self.headers.get("X-PV") != "1" or "application/json" not in self.headers.get("Content-Type", ""):
            return self.send_error(403)
        length = int(self.headers.get("Content-Length") or 0)
        if length > 20 * 1024 * 1024:
            return self.send_error(413)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self.send_json(400, {"error": "Неверный JSON"})
        self.dispatch(urlparse(self.path), body)

    def dispatch(self, url, body: dict):
        try:
            if url.path.startswith("/api/cli/"):
                auth = self.headers.get("Authorization", "")
                if not secrets.compare_digest(auth, f"Bearer {V.cli_token}"):
                    raise ApiError(401, "Нет доступа")
                result = cli_api(url.path, body, parse_qs(url.query))
            else:
                if self.command == "GET" and url.path != "/api/state":
                    raise ApiError(405, "Используйте POST")
                result = ui_api(url.path, body, self)
            self.send_json(200, result)
        except ApiError as e:
            self.send_json(e.status, {"error": e.message})
        except Exception as e:  # noqa: BLE001
            self.send_json(500, {"error": f"Внутренняя ошибка: {type(e).__name__}"})


def autolock_loop():
    while True:
        time.sleep(30)
        if V.unlocked:
            minutes = V.data["settings"].get("autolock_min", 240)
            if time.time() - V.last_activity > minutes * 60:
                V.audit("autolock")
                V.do_lock()


class ExclusiveServer(ThreadingHTTPServer):
    """Порт занимается монопольно: второй экземпляр сервера не сможет запуститься.
    (По умолчанию на Windows SO_REUSEADDR позволяет нескольким процессам слушать один порт.)"""
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


CODE = core.code_stamp()  # версия кода, на которой запущен сервер (vault ui перезапускает устаревший)


def main():
    try:
        srv = ExclusiveServer(("127.0.0.1", core.PORT), Handler)
    except OSError:
        print(f"Порт {core.PORT} занят — сервер, вероятно, уже запущен.", file=sys.stderr)
        sys.exit(1)
    session = core.data_dir() / "session.json"
    session.write_text(json.dumps({"port": core.PORT, "token": V.cli_token, "pid": os.getpid()}), "utf-8")
    threading.Thread(target=autolock_loop, daemon=True).start()
    try:
        srv.serve_forever()
    finally:
        session.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
