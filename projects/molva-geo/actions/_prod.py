"""Общие функции сценариев прода molvageo.ru. Запускаются только через `vault do` (доступы — из сейфа)."""
import hashlib
import json
import os
import shlex
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

FOLDER = os.environ["VAULT_FOLDER"]
PROJECT_DIR = Path(os.environ["VAULT_PROJECT_DIR"])
SITE = "https://molvageo.ru"
REMOTE = "backend"  # корень сайта на сервере (~/backend)

# Что выкладывается. content/ НЕ выкладывается: тексты правят через админку прямо на проде.
CODE_DIRS = ("app/", "public/")
ROOT_FILES = {".htaccess", "site.local.example.php"}
NEVER = {"public/robots.txt"}  # сайт пишет его сам по настройкам


def deployable(path: str) -> bool:
    return path not in NEVER and (path.startswith(CODE_DIRS) or path in ROOT_FILES)


def git(*args: str, binary: bool = False):
    r = subprocess.run(["git", *args], cwd=FOLDER, capture_output=True)
    if r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)}: {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout if binary else r.stdout.decode("utf-8")


_blob_cache: dict = {}


def blob(commit: str, path: str) -> bytes:
    key = (commit, path)
    if key not in _blob_cache:
        _blob_cache[key] = git("show", f"{commit}:{path}", binary=True)
    return _blob_cache[key]


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def base_commit() -> str:
    """Коммит, который сейчас на проде: последний успешный `vault do deploy` или исходная точка."""
    last = os.environ.get("VAULT_LAST_DEPLOY", "").strip()
    if last:
        return last
    return (PROJECT_DIR / "actions" / "initial_base.txt").read_text("utf-8").split()[0]


def _ssh_opts() -> list:
    return ["-i", os.environ["SFTP_KEY_FILE"], "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
            "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=20"]


def _target() -> str:
    return f"{os.environ['SFTP_USER']}@{os.environ['SFTP_HOST']}"


def ssh(remote: str) -> tuple[int, str]:
    r = subprocess.run(["ssh", *_ssh_opts(), "-p", os.environ.get("SFTP_PORT", "22"), _target(), remote],
                       capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def remote_md5(paths: list[str]) -> dict:
    """md5 файлов на проде; отсутствующих файлов в ответе нет."""
    out = {}
    for i in range(0, len(paths), 80):
        part = paths[i:i + 80]
        _, text = ssh(f"cd {REMOTE} && md5sum " + " ".join(shlex.quote(p) for p in part) + " 2>/dev/null; true")
        for line in text.splitlines():
            bits = line.split(None, 1)
            if len(bits) == 2 and len(bits[0]) == 32:
                out[bits[1].strip()] = bits[0]
    return out


def upload(commit: str, path: str) -> None:
    """Залить файл ровно в том виде, как он в коммите (не из рабочей папки)."""
    with tempfile.NamedTemporaryFile(delete=False) as f:
        f.write(blob(commit, path))
        tmp = f.name
    try:
        r = subprocess.run(["scp", "-q", *_ssh_opts(), "-P", os.environ.get("SFTP_PORT", "22"), tmp,
                            f"{_target()}:{REMOTE}/{path}"], capture_output=True)
        if r.returncode != 0:
            raise SystemExit(f"не удалось залить {path}: {r.stderr.decode('utf-8', 'replace').strip()}")
    finally:
        os.unlink(tmp)


def http(path: str, timeout: int = 30) -> tuple[int, str]:
    req = urllib.request.Request(SITE + path, headers={"User-Agent": "station-deploy"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e)


def api(name: str) -> tuple[int, str]:
    return http(f"/api/{name}?key=" + urllib.parse.quote(os.environ["DEPLOY_KEY"], safe=""))


def health_report() -> bool:
    code, body = api("health")
    if code != 200:
        print(f"  ✗ /api/health ответил {code}")
        return False
    h = json.loads(body)
    ok = h.get("pdo_sqlite") and h.get("data_writable") and isinstance(h.get("leads"), int)
    print(f"  {'✓' if ok else '✗'} здоровье: PHP {h.get('php')}, база {'OK' if isinstance(h.get('leads'), int) else h.get('leads')}"
          f" (заявок {h.get('leads')}), почта {'вкл' if h.get('mail') else 'ВЫКЛ'}, Telegram {'вкл' if h.get('telegram') else 'выкл'},"
          f" noindex {h.get('noindex')}")
    if h.get("last_error"):
        print(f"    последняя фатальная ошибка PHP: {str(h['last_error'])[:160]}")
    home, _ = http("/")
    print(f"  {'✓' if home == 200 else '✗'} главная: HTTP {home}")
    return bool(ok) and home == 200
