"""ProjectVault — ядро: шифрование, модель данных, типы секретов, маскирование.

Хранилище — один файл vault.enc в папке данных (<папка программы>\\data).
Ключ выводится из мастер-пароля через scrypt, данные шифруются AES-256-GCM.
"""
from __future__ import annotations

import base64
import datetime as _dt
import json
import os
import re
import secrets
import shutil
import string
import urllib.parse
import uuid
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

APP_DIR = Path(__file__).resolve().parent


def code_stamp() -> str:
    """Версия кода Базы — время последней правки её .py-файлов. По ней видно, что сервер устарел."""
    return str(max(int(p.stat().st_mtime) for p in APP_DIR.glob("*.py")))
PORT = int(os.environ.get("VAULT_PORT", "47821"))
NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
GROUP_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def data_dir() -> Path:
    """Папка данных — рядом с программой (…\\ProjectVault\\data).

    Не %LOCALAPPDATA%: программы из Microsoft Store (в т.ч. Claude) получают «песочницу», и запись туда
    уходит в Packages\\…\\LocalCache. Сейф, запущенный из Claude и с ярлыка, видел разные папки (25.11.2026).
    """
    base = os.environ.get("VAULT_HOME")
    d = Path(base) if base else APP_DIR / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def legacy_vaults() -> list[str]:
    """Сейфы в старых местах — чтобы не предложить «создать новый», когда старый просто лежит в другой папке."""
    if os.environ.get("VAULT_HOME"):
        return []
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    candidates = [local / "ProjectVault", Path.home() / "ProjectVault-Data"]
    if (local / "Packages").is_dir():
        candidates += sorted((local / "Packages").glob("*/LocalCache/Local/ProjectVault"))
    here = data_dir().resolve()
    return [str(c / "vault.enc") for c in candidates if (c / "vault.enc").is_file() and c.resolve() != here]


def now_iso() -> str:
    return _dt.datetime.now().replace(microsecond=0).isoformat()


# ---------------------------------------------------------------- типы секретов

SECTIONS = {"project": "Проекты", "agent": "Агенты и MCP", "personal": "Личное"}
STATUSES = {"active": "Активен", "paused": "На паузе", "closed": "Закрыт"}

# key — имя поля; secret — значение скрыто от Claude и маскируется в выводе;
# kind — text | multiline | file; env — суффикс переменной окружения.
TYPES: dict[str, dict] = {
    "token": {"label": "Токен / API-ключ", "fields": [
        {"key": "value", "label": "Токен", "secret": True, "kind": "text", "env": ""},
    ]},
    "password": {"label": "Логин + пароль", "fields": [
        {"key": "login", "label": "Логин (если есть)", "secret": False, "kind": "text", "env": "_LOGIN",
         "optional": True},
        {"key": "password", "label": "Пароль", "secret": True, "kind": "text", "env": "_PASSWORD"},
        {"key": "url", "label": "Адрес входа (необязательно)", "secret": False, "kind": "text",
         "env": "_URL", "optional": True},
    ]},
    "server": {"label": "Сервер (SSH)", "fields": [
        {"key": "host", "label": "Хост / IP", "secret": False, "kind": "text", "env": "_HOST"},
        {"key": "port", "label": "Порт", "secret": False, "kind": "text", "env": "_PORT",
         "default": "22"},
        {"key": "user", "label": "Пользователь", "secret": False, "kind": "text", "env": "_USER"},
        {"key": "private_key", "label": "Приватный SSH-ключ (файл)", "secret": True, "kind": "file",
         "env": "_KEY_FILE", "optional": True},
        {"key": "password", "label": "Пароль (если без ключа)", "secret": True, "kind": "text",
         "env": "_PASSWORD", "optional": True},
    ]},
    "file": {"label": "Файл (JSON, сертификат, ключ)", "fields": [
        {"key": "content", "label": "Файл", "secret": True, "kind": "file", "env": "_FILE"},
    ]},
    "connection": {"label": "Строка подключения (БД и т.п.)", "fields": [
        {"key": "value", "label": "Строка подключения", "secret": True, "kind": "text", "env": ""},
    ]},
    "note": {"label": "Секретная заметка", "fields": [
        {"key": "value", "label": "Текст", "secret": True, "kind": "multiline", "env": ""},
    ]},
}


def type_fields(type_name: str) -> list[dict]:
    if type_name not in TYPES:
        raise ValueError(f"Неизвестный тип секрета: {type_name}")
    return TYPES[type_name]["fields"]


def field_is_hidden(secret: dict, field: dict) -> bool:
    return bool(field["secret"] or secret.get("hide_all"))


def env_names(secret: dict) -> list[str]:
    return [secret["name"] + f["env"] for f in type_fields(secret["type"])]


# ---------------------------------------------------------------- шифрование

KDF_N, KDF_R, KDF_P = 2 ** 17, 8, 1


def derive_key(password: str, salt: bytes, n: int = KDF_N, r: int = KDF_R, p: int = KDF_P) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(password.encode("utf-8"))


class WrongPassword(Exception):
    pass


class VaultFile:
    """Зашифрованный файл хранилища."""

    def __init__(self, directory: Path | None = None):
        self.dir = directory or data_dir()
        self.path = self.dir / "vault.enc"
        self.backup_dir = self.dir / "backups"

    def exists(self) -> bool:
        return self.path.exists()

    def _read_header(self) -> dict:
        return json.loads(self.path.read_text("utf-8"))

    def create(self, password: str) -> tuple[bytes, dict, dict]:
        if self.exists():
            raise RuntimeError("Хранилище уже создано")
        salt = secrets.token_bytes(16)
        kdf = {"name": "scrypt", "n": KDF_N, "r": KDF_R, "p": KDF_P,
               "salt": base64.b64encode(salt).decode()}
        key = derive_key(password, salt)
        data = new_vault_data()
        self.save(data, key, kdf)
        return key, kdf, data

    def unlock(self, password: str) -> tuple[bytes, dict, dict]:
        header = self._read_header()
        kdf = header["kdf"]
        key = derive_key(password, base64.b64decode(kdf["salt"]), kdf["n"], kdf["r"], kdf["p"])
        return key, kdf, self.decrypt(header, key)

    def check_password(self, password: str, key: bytes) -> bool:
        kdf = self._read_header()["kdf"]
        candidate = derive_key(password, base64.b64decode(kdf["salt"]), kdf["n"], kdf["r"], kdf["p"])
        return secrets.compare_digest(candidate, key)

    @staticmethod
    def decrypt(header: dict, key: bytes) -> dict:
        aad = json.dumps(header["kdf"], sort_keys=True).encode()
        try:
            plain = AESGCM(key).decrypt(base64.b64decode(header["nonce"]),
                                        base64.b64decode(header["ct"]), aad)
        except InvalidTag as exc:
            raise WrongPassword("Неверный мастер-пароль") from exc
        return json.loads(plain.decode("utf-8"))

    def save(self, data: dict, key: bytes, kdf: dict) -> None:
        aad = json.dumps(kdf, sort_keys=True).encode()
        nonce = secrets.token_bytes(12)
        ct = AESGCM(key).encrypt(nonce, json.dumps(data, ensure_ascii=False).encode("utf-8"), aad)
        header = {"format": "projectvault", "version": 1, "kdf": kdf,
                  "nonce": base64.b64encode(nonce).decode(), "ct": base64.b64encode(ct).decode()}
        self._backup()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(header), "utf-8")
        os.replace(tmp, self.path)

    def _backup(self) -> None:
        """Перед каждой записью: vault.enc.bak + одна копия в день (храним 30 последних)."""
        if not self.path.exists():
            return
        shutil.copy2(self.path, self.path.with_suffix(".enc.bak"))
        self.backup_dir.mkdir(exist_ok=True)
        daily = self.backup_dir / f"vault-{_dt.date.today().isoformat()}.enc"
        if not daily.exists():
            shutil.copy2(self.path, daily)
        old = sorted(self.backup_dir.glob("vault-*.enc"))
        for f in old[:-30]:
            f.unlink(missing_ok=True)


def new_vault_data() -> dict:
    return {"version": 1, "settings": {"autolock_min": 240}, "groups": []}


# ---------------------------------------------------------------- генерация

def generate_value(length: int = 32, symbols: bool = False) -> str:
    alphabet = string.ascii_letters + string.digits + ("-_!@#%^*+=" if symbols else "-_")
    while True:
        v = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.isdigit() for c in v) and any(c.isupper() for c in v) and any(c.islower() for c in v):
            return v


def new_id() -> str:
    return uuid.uuid4().hex[:12]


# ---------------------------------------------------------------- маскирование

MASK = b"***"


def _variants(raw: bytes) -> list[bytes]:
    out = {raw}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    out.add(base64.b64encode(raw))
    if text is not None:
        out.add(urllib.parse.quote(text, safe="").encode())
        out.add(urllib.parse.quote_plus(text).encode())
        out.add(json.dumps(text)[1:-1].encode())
        # многострочные значения (PEM-ключи и т.п.) — маскируем каждую строку
        if "\n" in text:
            for line in text.splitlines():
                line = line.strip()
                # строки-рамки «-----BEGIN … KEY-----» одинаковы у всех ключей — это не секрет
                if len(line) >= 8 and not line.startswith("-----"):
                    out.add(line.encode())
    return [v for v in out if len(v) >= 4]


def mask_patterns(values: list[bytes | str]) -> list[bytes]:
    pats: set[bytes] = set()
    for v in values:
        if v is None:
            continue
        raw = v.encode("utf-8") if isinstance(v, str) else v
        if len(raw.strip()) < 4:
            continue
        pats.update(_variants(raw))
    return sorted(pats, key=len, reverse=True)


def mask_bytes(data: bytes, patterns: list[bytes]) -> bytes:
    for p in patterns:
        if p in data:
            data = data.replace(p, MASK)
    return data


def mask_text(text: str, patterns: list[bytes]) -> str:
    return mask_bytes(text.encode("utf-8", "replace"), patterns).decode("utf-8", "replace")


# ---------------------------------------------------------------- известные форматы ключей

LEAK_PATTERNS = [
    ("Приватный ключ (PEM)", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS Access Key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub токен", re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}")),
    ("Slack токен", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("Stripe ключ", re.compile(r"\b(sk|rk)_(live|test)_[A-Za-z0-9]{16,}")),
    ("OpenAI/Anthropic ключ", re.compile(r"\bsk-(ant-)?[A-Za-z0-9_-]{20,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("Telegram bot token", re.compile(r"\b\d{8,10}:AA[0-9A-Za-z_-]{33}\b")),
    ("Пароль в URL", re.compile(r"[a-z][a-z0-9+.-]*://[^\s:/@]+:[^\s@/]{3,}@[^\s]+", re.I)),
]


def scan_text(text: str, known: list[tuple[str, str]]) -> list[dict]:
    """known — список (имя секрета, значение). Возвращает находки без значений."""
    findings = []
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        if "vault-scan: ignore" in line:  # заведомо поддельные ключи в тестах
            continue
        for name, value in known:
            if value and value in line:
                findings.append({"line": i, "what": f"значение секрета {name} из сейфа"})
        for label, rx in LEAK_PATTERNS:
            if rx.search(line):
                findings.append({"line": i, "what": label})
    return findings


# ---------------------------------------------------------------- проектные файлы

def find_project_link(start: Path) -> tuple[Path, dict] | None:
    """Ищет .vault.json вверх от start."""
    p = start.resolve()
    for d in [p, *p.parents]:
        f = d / ".vault.json"
        if f.is_file():
            try:
                return d, json.loads(f.read_text("utf-8"))
            except (OSError, ValueError):
                return None
    return None


def protected_file() -> Path:
    return data_dir() / "protected.json"


def load_protected() -> list[dict]:
    try:
        return json.loads(protected_file().read_text("utf-8"))
    except (OSError, ValueError):
        return []


def add_protected(path: Path, root: Path | None) -> None:
    items = load_protected()
    key = os.path.normcase(str(path.resolve()))
    if not any(os.path.normcase(i["path"]) == key for i in items):
        item = {"path": str(path.resolve()), "root": str(root.resolve()) if root else None, "added": now_iso()}
        if path.is_dir():
            item["dir"] = True  # закрыта папка целиком, вместе с файлами, которые появятся позже
        items.append(item)
        protected_file().write_text(json.dumps(items, ensure_ascii=False, indent=1), "utf-8")
