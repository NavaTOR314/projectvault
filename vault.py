"""vault — команда для работы с «Сейфом проектов».

Значения секретов никогда не печатаются: они подставляются в запускаемые
команды, а их вывод маскируется (значения заменяются на ***).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import station
import vault_core as core

HELP = """\
База — проекты, ядро, проверки, действия (архитектура: docs/ARCHITECTURE.md):

  vault projects                            реестр проектов: папки, статус, кто занял, последние действия
  vault context [-g ПРОЕКТ]                 контекст проекта для нейросети (по текущей папке) или Базы
  vault init ПРОЕКТ [--title Т] [--client К]
                                            зарегистрировать текущую папку как проект (в папке ничего не создаётся)
  vault note [-g ПРОЕКТ] ТЕКСТ [--by КТО]   запись в журнал проекта
  vault check [-g ПРОЕКТ] [ИМЯ ...]         запустить проверки проекта, поставить отметки для текущего коммита
  vault do [-g ПРОЕКТ] ДЕЙСТВИЕ [--dry-run] [--by КТО]
                                            выполнить действие проекта (deploy и т.п.) через ограничители
  vault claim [-g ПРОЕКТ] --by КТО [--task ЗАДАЧА] / vault release [--force]
                                            занять / освободить проект (один исполнитель на проект)
  vault sync                                подключить скилы, агентов и общие правила Базы к Claude (и Codex/Gemini)

Сейф — доступы:

  vault ui                                  открыть интерфейс (и запустить сервер)
  vault status                              состояние сейфа
  vault list [-g ПРОЕКТ] [--all]            проекты и названия доступов (без значений)
  vault init ПРОЕКТ [--section project|agent|personal] [--title "Название"]
                                            подготовить текущую папку проекта
  vault run [-g ПРОЕКТ[,ПРОЕКТ2]] [--only A,B] -- команда ...
                                            запустить команду с доступами в переменных окружения
  vault render [-g ПРОЕКТ] ШАБЛОН ФАЙЛ      собрать конфиг из шаблона с {{ИМЯ}}
  vault ssh [-g ПРОЕКТ] СЕРВЕР -- команда   выполнить команду на сервере по SSH-ключу из сейфа
  vault push [-g ПРОЕКТ] (ШАБЛОН | --from-secret ИМЯ) --server СЕРВЕР --to /путь [--mode 600]
                                            записать файл с секретами на сервер
  vault pipe [-g ПРОЕКТ] ИМЯ -- команда     передать значение в stdin команды (gh secret set и т.п.)
  vault gen [-g ПРОЕКТ] ИМЯ [--field F] [--type T] [--length 32] [--symbols] [-- команда]
                                            сгенерировать новое значение (никто его не увидит);
                                            с командой — сохранить, только если она успешна
                                            (новое значение в $VAULT_NEW_VALUE)
  vault scan [--staged] [ПУТЬ ...]          проверить файлы на утёкшие секреты
  vault protect ФАЙЛ|ПАПКА ...              запретить Claude читать файл или папку целиком
  vault doctor                              проверка надёжности: копии, утечки, маскирование, защита
  vault backup ПАПКА                        зашифрованная копия сейфа (облако, флешка)
  vault legacy [--remove]                   старые копии сейфа (до переезда) — показать / убрать в Корзину

ПРОЕКТ можно не указывать внутри папки проекта (зарегистрированной через vault init).
"""


# ---------------------------------------------------------------- вывод

def out(msg: str = "") -> None:
    print(msg, flush=True)


def die(msg: str, code: int = 2) -> None:
    if sys.stderr is None or sys.stdout is None:  # запуск без консоли (ярлык) — показать окно
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, "База", 0x10)
        except (OSError, AttributeError):
            pass
    else:
        print(f"vault: {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


def _port_alive(port: int) -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- связь с сервером

SERVER_SCRIPT = core.APP_DIR / "server.py"


def _session() -> dict | None:
    try:
        return json.loads((core.data_dir() / "session.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _request(path: str, body: dict | None, sess: dict, timeout: float = 30) -> tuple[int, dict]:
    url = f"http://127.0.0.1:{sess['port']}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    req.add_header("Authorization", f"Bearer {sess['token']}")
    req.add_header("X-PV", "1")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {"error": f"HTTP {e.code}"}


MISMATCH = ("Сервер сейфа уже запущен, но не отвечает этой команде (не совпадает ключ сессии). "
            "Перезагрузите компьютер или завершите процессы pythonw.exe в диспетчере задач и попробуйте снова.")


def start_server() -> dict:
    # Сначала быстрая проверка порта: на Windows отказ в соединении с закрытым портом
    # приходит только через ~2 с, поэтому без неё запуск заметно тормозит.
    if _port_alive(core.PORT):
        sess = _session()
        if sess:
            try:
                code, _ = _request("/api/cli/status", None, sess, timeout=5)
                if code == 200:
                    return sess
            except (urllib.error.URLError, OSError):
                pass
        die(MISMATCH)
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else sys.executable)
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    subprocess.Popen([exe, str(SERVER_SCRIPT)], cwd=str(core.APP_DIR), creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True)
    for _ in range(100):
        time.sleep(0.1)
        if not _port_alive(core.PORT):
            continue
        sess = _session()
        if sess:
            try:
                code, _ = _request("/api/cli/status", None, sess, timeout=2)
                if code == 200:
                    return sess
            except (urllib.error.URLError, OSError):
                pass
    die("не удалось запустить сервер сейфа")
    raise SystemExit


def call(path: str, body: dict | None = None) -> dict:
    sess = start_server()
    code, res = _request(path, body, sess)
    if code != 200:
        die(res.get("error", f"ошибка {code}"), 3 if code == 423 else 2)
    return res


# ---------------------------------------------------------------- проект и секреты

def current_group() -> str | None:
    p = station.project_for_path(Path.cwd())
    if p:
        return p.get("vault_group") or p["id"]
    link = core.find_project_link(Path.cwd())  # старый способ привязки (.vault.json)
    return link[1]["group"] if link else None


def resolve_groups(arg: str | None) -> list[str]:
    if arg:
        groups = []
        for g in (x.strip() for x in arg.split(",")):
            if not g:
                continue
            try:
                groups.append(station.load_project(g).get("vault_group") or g)
            except station.StationError:
                groups.append(g)
        return groups
    g = current_group()
    if g:
        return [g]
    die("укажите проект: -g <код> (или выполните «vault init <код>» в папке проекта). Список: vault projects")
    return []


def current_project(arg: str | None) -> dict:
    try:
        if arg:
            try:
                return station.load_project(arg)
            except station.StationError:
                for p in station.all_projects():
                    if p.get("vault_group") == arg:
                        return p
                raise
        p = station.project_for_path(Path.cwd())
        if p:
            return p
    except station.StationError as e:
        die(str(e))
    die("эта папка не зарегистрирована в Базе: укажите -g <проект> или выполните vault init <код>. Список: vault projects")
    raise SystemExit


def _guard(group: str) -> dict:
    for p in station.all_projects():
        if (p.get("vault_group") or p["id"]) == group:
            return p.get("guard") or {}
    return {}


def fetch(groups: list[str], action: str, detail: str, only: list[str] | None = None) -> list[dict]:
    secs = []
    for g in groups:
        guard = _guard(g)
        guarded = {n.upper() for n in guard.get("secrets", [])}
        allowed = action in guard.get("allow", ["do"])
        if guarded and not allowed and only and guarded & set(only):
            die(f"доступ {', '.join(sorted(guarded & set(only)))} проекта {g} охраняется: он выдаётся только через "
                + ", ".join("vault " + x for x in guard.get("allow", ["do"]))
                + ". Для выкладки используйте действие проекта (vault context → «Проверки и действия»).")
        res = call("/api/cli/secrets", {"group": g, "action": action, "detail": detail, "only": only})
        dropped = []
        for s in res["secrets"]:
            if guarded and not allowed and s["name"] in guarded:
                dropped.append(s["name"])
                continue
            s["group"] = g
            secs.append(s)
        if dropped:
            print(f"vault: охраняемые доступы не выданы ({', '.join(dropped)}) — они только через "
                  + ", ".join("vault " + x for x in guard.get("allow", ["do"])), file=sys.stderr, flush=True)
    if only:
        missing = set(only) - {s["name"] for s in secs}
        if missing:
            die("нет таких секретов: " + ", ".join(sorted(missing)))
    return secs


def _restrict_acl(path: Path) -> None:
    if os.name != "nt":
        os.chmod(path, 0o600)
        return
    user = os.environ.get("USERNAME", "")
    dom = os.environ.get("USERDOMAIN", "")
    who = f"{dom}\\{user}" if dom else user
    subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{who}:F"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


class TempFiles:
    """Временные файлы с секретами (SSH-ключи и т.п.) — удаляются после команды."""

    def __init__(self):
        base = core.data_dir() / "tmp"
        base.mkdir(exist_ok=True)
        for old in base.iterdir():  # подчистить забытые
            try:
                if time.time() - old.stat().st_mtime > 3600:
                    shutil.rmtree(old, ignore_errors=True)
            except OSError:
                pass
        self.dir = base / os.urandom(8).hex()
        self.dir.mkdir()

    def write(self, name: str, raw: bytes) -> Path:
        p = self.dir / name
        p.write_bytes(raw)
        _restrict_acl(p)
        return p

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def build_env(secrets: list[dict], tmp: TempFiles | None) -> tuple[dict, list, dict]:
    """→ (переменные, скрытые значения для маскирования, содержимое файлов по имени переменной)."""
    env, hidden, files = {}, [], {}
    for s in secrets:
        for f in core.type_fields(s["type"]):
            v = s["values"].get(f["key"])
            if not v:
                continue
            var = s["name"] + f["env"]
            if f["kind"] == "file":
                raw = base64.b64decode(v)
                if f["key"] == "private_key" and not raw.endswith(b"\n"):
                    raw += b"\n"
                files[var] = raw
                env[var] = str(tmp.write(var.lower(), raw)) if tmp else "<файл>"
                hidden.append(raw)
            else:
                env[var] = v
                if core.field_is_hidden(s, f):
                    hidden.append(v)
    return env, hidden, files


# ---------------------------------------------------------------- запуск с маскированием

def _held(buf: bytes, patterns: list[bytes]) -> int:
    best = 0
    for p in patterns:
        for k in range(min(len(p) - 1, len(buf)), best, -1):
            if buf.endswith(p[:k]):
                best = k
                break
    return best


def _pump(src, dst, patterns: list[bytes]):
    q: queue.Queue = queue.Queue()

    def reader():
        while True:
            chunk = src.read1(65536)
            q.put(chunk)
            if not chunk:
                break

    threading.Thread(target=reader, daemon=True).start()
    buf = b""

    def emit(data: bytes):
        if data:
            dst.write(data)
            dst.flush()

    while True:
        try:
            chunk = q.get(timeout=0.3)
        except queue.Empty:
            emit(core.mask_bytes(buf, patterns))
            buf = b""
            continue
        if not chunk:
            emit(core.mask_bytes(buf, patterns))
            return
        buf = core.mask_bytes(buf + chunk, patterns)
        hold = _held(buf, patterns)
        emit(buf[: len(buf) - hold])
        buf = buf[len(buf) - hold:]


def run_masked(argv: list[str], extra_env: dict, hidden: list, stdin_data: bytes | None = None,
               cwd: str | None = None, out_stream=None, err_stream=None) -> int:
    env = dict(os.environ)
    env.update(extra_env)
    exe = shutil.which(argv[0], path=env.get("PATH"))
    if not exe:
        die(f"команда не найдена: {argv[0]}")
    patterns = core.mask_patterns(hidden)
    try:
        p = subprocess.Popen([exe, *argv[1:]], env=env, cwd=cwd,
                             stdin=subprocess.PIPE if stdin_data is not None else None,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        die(f"не удалось запустить {argv[0]}: {e}")
        raise
    threads = [threading.Thread(target=_pump, args=(p.stdout, out_stream or sys.stdout.buffer, patterns)),
               threading.Thread(target=_pump, args=(p.stderr, err_stream or sys.stderr.buffer, patterns))]
    for t in threads:
        t.start()
    if stdin_data is not None:
        try:
            p.stdin.write(stdin_data)
            p.stdin.close()
        except OSError:
            pass
    try:
        code = p.wait()
    except KeyboardInterrupt:
        p.terminate()
        code = p.wait()
    for t in threads:
        t.join()
    return code


def cmd_text(argv: list[str], hidden: list) -> str:
    return core.mask_text(subprocess.list2cmdline(argv), core.mask_patterns(hidden))[:400]


# ---------------------------------------------------------------- защита файлов проекта

# Личные исключения git (.git/info/exclude): действуют только на этом компьютере и не попадают в репозиторий
LOCAL_EXCLUDES = [
    "# База: локальные исключения (в репозиторий не попадают)",
    ".claude/", ".env", ".env.*", "!.env.example", "*.pem", "*.key", "*.p12", "*.pfx",
]


def project_root(start: Path) -> Path:
    p = station.project_for_path(start)
    if p:
        return Path(p["folder"])
    link = core.find_project_link(start)
    if link:
        return link[0]
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(start), capture_output=True,
                           text=True, check=False)
        if r.returncode == 0 and r.stdout.strip():
            return Path(r.stdout.strip())
    except OSError:
        pass
    return start


def exclude_add(root: Path, lines: list[str]) -> list[str]:
    """Добавить строки в .git/info/exclude (если папка — git-репозиторий)."""
    code, gd = station.git(str(root), "rev-parse", "--git-dir")
    if code != 0:
        return []
    ex = (root / gd if not os.path.isabs(gd) else Path(gd)) / "info" / "exclude"
    ex.parent.mkdir(parents=True, exist_ok=True)
    existing = ex.read_text("utf-8").splitlines() if ex.exists() else []
    new = [ln for ln in lines if not ln.startswith("#") and ln not in existing]
    if not new:
        return []
    block = ([""] if existing and existing[-1] != "" else []) + ([lines[0]] if lines[0].startswith("#") and lines[0] not in existing else []) + new
    with open(ex, "a", encoding="utf-8", newline="\n") as f:
        if existing and not ex.read_bytes().endswith(b"\n"):
            f.write("\n")
        f.write("\n".join(block) + "\n")
    return new


def gitignore_add(root: Path, lines: list[str]) -> list[str]:
    gi = root / ".gitignore"
    existing = gi.read_text("utf-8").splitlines() if gi.exists() else []
    new = [ln for ln in lines if ln.startswith("#") is False and ln not in existing]
    if not new:
        return []
    block = [] if not existing or existing[-1] == "" else [""]
    if lines[0].startswith("#") and lines[0] not in existing:
        block.append(lines[0])
    block += new
    with open(gi, "a", encoding="utf-8", newline="\n") as f:
        if existing and not gi.read_bytes().endswith(b"\n"):
            f.write("\n")
        f.write("\n".join(block) + "\n")
    return new


def claude_deny_add(root: Path, rules: list[str]) -> None:
    sf = root / ".claude" / "settings.local.json"
    sf.parent.mkdir(exist_ok=True)
    try:
        data = json.loads(sf.read_text("utf-8")) if sf.exists() else {}
    except ValueError:
        out(f"  ! {sf} повреждён — правила не добавлены")
        return
    deny = data.setdefault("permissions", {}).setdefault("deny", [])
    for r in rules:
        if r not in deny:
            deny.append(r)
    sf.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")


def protect_file(path: Path) -> None:
    path = path.resolve()
    root = project_root(path.parent)
    core.add_protected(path, root)
    try:
        rel = path.relative_to(root.resolve()).as_posix()
    except ValueError:
        return
    # Чтение закрывает хук Claude (protected.json); от git — личное исключение, не .gitignore заказчика
    exclude_add(root, ["# База: файлы, собранные из сейфа", "/" + rel + ("/" if path.is_dir() else "")])


# ---------------------------------------------------------------- команды

def _stop_stale_server() -> bool:
    """Сервер запущен на старом коде (Базу обновили) — остановить. Сейф при этом заблокируется."""
    sess = _session()
    if not sess:
        return False
    try:
        code, st = _request("/api/cli/status", None, sess, timeout=5)
    except (urllib.error.URLError, OSError):
        return False
    if code != 200 or st.get("code") == core.code_stamp():
        return False
    try:  # pid — того сервера, что ответил с ключом из session.json; запись сейфа атомарна (os.replace)
        os.kill(int(sess["pid"]), signal.SIGTERM)
    except (OSError, KeyError, ValueError):
        return False
    for _ in range(50):
        if not _port_alive(core.PORT):
            return True
        time.sleep(0.1)
    return True


def c_ui(a):
    url = f"http://127.0.0.1:{core.PORT}"
    restarted = _port_alive(core.PORT) and _stop_stale_server()
    if not _port_alive(core.PORT):  # интерфейсу ключ сессии не нужен — достаточно, что сервер слушает
        start_server()
    webbrowser.open(url)
    if restarted:
        out("Код Базы обновился — сервер перезапущен, сейф заблокирован.")
    out(f"Сейф открыт в браузере: {url}")


def c_status(a):
    res = call("/api/cli/status")
    if not res["initialized"]:
        out(f"Сейф ещё не создан. Откройте {res['url']} и задайте мастер-пароль.")
    elif res["unlocked"]:
        out("Сейф разблокирован.")
    else:
        out(f"Сейф заблокирован. Откройте {res['url']} и введите мастер-пароль.")
    g = current_group()
    if g:
        out(f"Текущая папка привязана к проекту: {g}")


def _print_group(g: dict, statuses=core.STATUSES):
    out(f"{g['name']} — {g['title']}  [{core.SECTIONS.get(g['section'], g['section'])}, "
        f"{statuses.get(g['status'], g['status'])}]")
    if g.get("folder"):
        out(f"  Папка: {g['folder']}")
    if g.get("description"):
        out(f"  Описание: {g['description']}")
    if g["status"] == "closed":
        out("  Проект закрыт — доступы не выдаются.")
    if not g["secrets"]:
        out("  Доступов пока нет. Попросите пользователя добавить их в интерфейсе сейфа.")
        return
    out(f"  Переменные для «vault run -g {g['name']} -- …»:")
    for s in g["secrets"]:
        label = core.TYPES[s["type"]]["label"]
        note = f"  — {s['note']}" if s.get("note") else ""
        out(f"  {s['name']}  ({label}){note}")
        for f in s["fields"]:
            if not f["set"]:
                continue
            if f["kind"] == "file":
                shown = "*** (файл в сейфе; при запуске — путь к временной копии)"
            elif f["hidden"]:
                shown = "*** (скрыто)"
            else:
                shown = f.get("value", "")
            out(f"      {f['env']:<28} {shown}")


def c_list(a):
    if a.all or (not a.g and not current_group()):
        res = call("/api/cli/list")
        if not res["groups"]:
            out("В сейфе пока нет проектов.")
        for sec, title in core.SECTIONS.items():
            items = [g for g in res["groups"] if g["section"] == sec]
            if not items:
                continue
            out(f"{title}:")
            for g in items:
                names = ", ".join(s["name"] for s in g["secrets"]) or "—"
                st = "" if g["status"] == "active" else f" [{core.STATUSES[g['status']]}]"
                out(f"  {g['name']:<22} {g['title']}{st}")
                out(f"  {'':<22} доступы: {names}")
        return
    for name in resolve_groups(a.g):
        res = call(f"/api/cli/list?group={urllib.parse.quote(name)}")
        for g in res["groups"]:
            _print_group(g)


def c_run(a, rest):
    if not rest:
        die("после -- укажите команду: vault run -- python app.py")
    groups = resolve_groups(a.g)
    only = [x.strip().upper() for x in a.only.split(",")] if a.only else None
    secrets = fetch(groups, "run", subprocess.list2cmdline(rest)[:400], only)
    tmp = TempFiles()
    try:
        env, hidden, _ = build_env(secrets, tmp)
        code = run_masked(rest, env, hidden)
    finally:
        tmp.cleanup()
    sys.exit(code)


PLACEHOLDER = re.compile(r"\{\{\s*([A-Z][A-Z0-9_]*)\s*\}\}")


def render_text(template: str, secrets: list[dict]) -> tuple[str, list[str]]:
    env, _, files = build_env(secrets, None)
    values = dict(env)
    for var, raw in files.items():
        values[var] = raw.decode("utf-8", "replace")
    missing = sorted({m for m in PLACEHOLDER.findall(template) if m not in values})
    if missing:
        die("в шаблоне неизвестные имена: " + ", ".join(missing) +
            "\nДоступные: " + ", ".join(sorted(values)))
    used = sorted(set(PLACEHOLDER.findall(template)))
    return PLACEHOLDER.sub(lambda m: values[m.group(1)], template), used


def c_render(a):
    tpl, dst = Path(a.template), Path(a.output)
    if not tpl.is_file():
        die(f"нет файла шаблона: {tpl}")
    if tpl.resolve() == dst.resolve():
        die("шаблон и результат должны быть разными файлами")
    groups = resolve_groups(a.g)
    secrets = fetch(groups, "render", f"{tpl} -> {dst}")
    text, used = render_text(tpl.read_text("utf-8"), secrets)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    _restrict_acl(dst)
    protect_file(dst)
    out(f"Готово: {dst} (подставлено: {', '.join(used) or 'ничего'}).")
    out("Файл закрыт от чтения Claude и исключён из git (локально, .git/info/exclude).")


def _find_server(spec: str, default_groups: list[str]) -> tuple[str, str]:
    if "/" in spec:
        g, n = spec.split("/", 1)
        return g, n.upper()
    return default_groups[0], spec.upper()


def _ssh_argv(srv: dict, keyfile: str, remote: str) -> list[str]:
    v = srv["values"]
    return ["ssh", "-i", keyfile, "-p", str(v.get("port") or 22),
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=20", f"{v['user']}@{v['host']}", remote]


def _get_server(group: str, name: str, action: str, detail: str) -> dict:
    srv = fetch([group], action, detail, [name])[0]
    if srv["type"] != "server":
        die(f"{name} — не сервер (тип {srv['type']})")
    if not srv["values"].get("private_key"):
        die(f"у сервера {name} нет SSH-ключа в сейфе. Работа по паролю через vault не поддерживается — "
            "добавьте ключ (см. README, раздел «SSH-ключ для сервера клиента»).")
    return srv


def c_ssh(a, rest):
    if not rest:
        die("после -- укажите команду для сервера: vault ssh PROD -- uptime")
    groups = resolve_groups(a.g)
    gname, sname = _find_server(a.server, groups)
    remote = " ".join(rest)
    srv = _get_server(gname, sname, "ssh", f"{sname}: {remote}"[:400])
    tmp = TempFiles()
    try:
        env, hidden, _ = build_env([srv], tmp)
        code = run_masked(_ssh_argv(srv, env[sname + "_KEY_FILE"], remote), {}, hidden)
    finally:
        tmp.cleanup()
    sys.exit(code)


def _sq(s: str) -> str:
    return "'" + s.replace("'", "'\"'\"'") + "'"


def c_push(a):
    groups = resolve_groups(a.g)
    if not re.fullmatch(r"[0-7]{3,4}", a.mode):
        die("--mode: права в виде 600, 640 и т.п.")
    gname, sname = _find_server(a.server, groups)
    srv = _get_server(gname, sname, "push", f"-> {sname}:{a.to}")
    if a.from_secret:
        secrets = fetch(groups, "push", f"{a.from_secret} -> {sname}:{a.to}")
        env, _, files = build_env(secrets, None)
        key = a.from_secret.upper()
        if key in files:
            content = files[key]
        elif key in env:
            content = env[key].encode("utf-8")
        else:
            die(f"нет переменной {key}. Доступные: " + ", ".join(sorted(env)))
            return
    else:
        tpl = Path(a.template or "")
        if not tpl.is_file():
            die("укажите шаблон или --from-secret ИМЯ")
        secrets = fetch(groups, "push", f"{tpl} -> {sname}:{a.to}")
        text, _ = render_text(tpl.read_text("utf-8"), secrets)
        content = text.encode("utf-8")
    remote_path = a.to
    d = remote_path.rsplit("/", 1)[0] if "/" in remote_path else "."
    remote = (f"umask 077 && mkdir -p {_sq(d or '/')} && cat > {_sq(remote_path + '.vaulttmp')} && "
              f"chmod {a.mode} {_sq(remote_path + '.vaulttmp')} && mv {_sq(remote_path + '.vaulttmp')} {_sq(remote_path)}")
    tmp = TempFiles()
    try:
        env, hidden, _ = build_env([srv], tmp)
        _, hidden2, _ = build_env(secrets, None)
        code = run_masked(_ssh_argv(srv, env[sname + "_KEY_FILE"], remote), {}, hidden + hidden2,
                          stdin_data=content)
    finally:
        tmp.cleanup()
    if code == 0:
        out(f"Записано на сервер {sname}: {remote_path} (права {a.mode}).")
    sys.exit(code)


def c_pipe(a, rest):
    if not rest:
        die("после -- укажите команду, например: vault pipe STRIPE_KEY -- gh secret set STRIPE_KEY")
    groups = resolve_groups(a.g)
    secrets = fetch(groups, "pipe", f"{a.name.upper()} -> {subprocess.list2cmdline(rest)}"[:400])
    env, hidden, files = build_env(secrets, None)
    key = a.name.upper()
    data = files.get(key) or (env[key].encode("utf-8") if key in env else None)
    if data is None:
        die(f"нет переменной {key}. Доступные: " + ", ".join(sorted(env)))
    tmp = TempFiles()
    try:
        env2, _, _ = build_env(secrets, tmp)
        code = run_masked(rest, env2, hidden, stdin_data=data)
    finally:
        tmp.cleanup()
    sys.exit(code)


def c_gen(a, rest):
    groups = resolve_groups(a.g)
    group = groups[0]
    name = a.name.upper()
    if not core.NAME_RE.match(name):
        die("название: A-Z, цифры и _, начинается с буквы")
    new = core.generate_value(a.length, a.symbols)
    if rest:
        secrets = fetch(groups, "gen", f"{name}: {subprocess.list2cmdline(rest)}"[:400])
        tmp = TempFiles()
        try:
            env, hidden, _ = build_env(secrets, tmp)
            env["VAULT_NEW_VALUE"] = new
            code = run_masked(rest, env, hidden + [new])
        finally:
            tmp.cleanup()
        if code != 0:
            out("Команда завершилась с ошибкой — новое значение НЕ сохранено, старое осталось.")
            sys.exit(code)
    call("/api/cli/set-field", {"group": group, "name": name, "field": a.field, "value": new,
                                "create": True, "type": a.type})
    out(f"Новое значение сохранено в {group}/{name}{'.' + a.field if a.field else ''} "
        f"({a.length} символов). Значение не показывается; старое — в истории сейфа.")


def _read_files_for_scan(a) -> dict[str, str]:
    files: dict[str, str] = {}
    if a.staged:
        r = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
                           capture_output=True, check=False)
        if r.returncode != 0:
            die("это не git-репозиторий")
        for name in filter(None, r.stdout.decode("utf-8", "replace").split("\0")):
            blob = subprocess.run(["git", "show", f":{name}"], capture_output=True, check=False).stdout
            if b"\0" in blob[:8000] or len(blob) > 5_000_000:
                continue
            files[name] = blob.decode("utf-8", "replace")
        return files
    skip = {".git", "node_modules", ".venv", "venv", "__pycache__", "vendor", "dist", "build"}
    for p in a.paths or ["."]:
        p = Path(p)
        items = [p] if p.is_file() else [x for x in p.rglob("*") if x.is_file()
                                          and not (set(x.relative_to(p).parts) & skip)]
        for f in items:
            try:
                if f.stat().st_size > 5_000_000:
                    continue
                raw = f.read_bytes()
            except OSError:
                continue
            if b"\0" in raw[:8000]:
                continue
            files[str(f)] = raw.decode("utf-8", "replace")
    return files


def c_scan(a):
    files = _read_files_for_scan(a)
    findings: dict = {}
    sess = None
    try:
        sess = start_server()
        code, res = _request("/api/cli/scan", {"files": files}, sess, timeout=120)
        if code == 200:
            findings = res["findings"]
        else:
            sess = None
    except SystemExit:
        sess = None
    if sess is None:
        print("vault: сейф заблокирован — проверка только по известным форматам ключей, "
              "без сверки со значениями из сейфа.", file=sys.stderr)
        for name, text in files.items():
            found = core.scan_text(text, [])
            if found:
                findings[name] = found
    if not findings:
        out(f"Проверено файлов: {len(files)}. Секретов не найдено.")
        return
    out("НАЙДЕНЫ ВОЗМОЖНЫЕ СЕКРЕТЫ:")
    for name, items in findings.items():
        for it in items:
            out(f"  {name}:{it['line']}  — {it['what']}")
    if a.staged:
        out("Коммит остановлен. Уберите секреты из файлов (используйте vault render / vault run).")
        out("Если это ложное срабатывание: git commit --no-verify")
    sys.exit(1)


def c_protect(a):
    for f in a.files:
        p = Path(f)
        if not p.exists():
            die(f"нет файла или папки: {p}")
        protect_file(p)
        out(f"Защищена папка (и всё, что в ней появится): {p.resolve()}" if p.is_dir() else f"Защищён: {p.resolve()}")


def _lan_ip() -> str | None:
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # пакеты не отправляются — только выбор сетевого интерфейса
            ip = s.getsockname()[0]
            return None if ip.startswith("127.") else ip
    except OSError:
        return None


def c_doctor(a):
    import io
    import socket
    problems = 0

    def line(ok: bool | None, text: str):
        nonlocal problems
        mark = "  OK   " if ok else ("  ??   " if ok is None else "  !!   ")
        if ok is False:
            problems += 1
        out(mark + text)

    out("Проверка надёжности «Сейфа проектов»\n")
    out("1. Не потеряются ли доступы")
    sess = start_server()
    code, st = _request("/api/cli/status", None, sess)
    if not st.get("unlocked"):
        die("сейф заблокирован — откройте его в браузере и запустите проверку снова", 3)
    out("   (идёт поиск значений по диску, это займёт до пары минут)")
    code, rep = _request("/api/cli/doctor", {"time_limit": a.time}, sess, timeout=a.time + 60)
    if code != 200:
        die(rep.get("error", f"ошибка {code}"))
    v = rep["vault"]
    line(True, f"Сейф: {v['groups']} проект(ов), {v['secrets']} доступ(ов); изменён {v['modified']}")
    good = [b for b in rep["backups"] if b["ok"]]
    bad = [b for b in rep["backups"] if b["ok"] is False]
    line(bool(good) and not bad,
         f"Резервные копии рядом с сейфом: {rep['backups_total']} ежедневных + последняя; "
         f"проверено расшифровкой: {len(good)} из {len(rep['backups'])}"
         + (f"; ПОВРЕЖДЕНЫ: {', '.join(b['name'] for b in bad)}" if bad else ""))
    if any(b["ok"] is None for b in rep["backups"]):
        line(None, "Часть копий зашифрована старым мастер-паролем — для них нужен старый пароль")
    line(None, "Копия вне этого компьютера: проверить нельзя. Сделайте: vault backup <папка облака или флешки>")
    line(None, "Мастер-пароль записан не на этом компьютере? Без него восстановить ничего нельзя.")

    out("\n2. Не засветились ли значения")
    line(not rep["audit_leaks"], "Журнал действий не содержит значений доступов" if not rep["audit_leaks"]
         else "В журнале найдены значения: " + ", ".join(rep["audit_leaks"]))
    line(rep["tmp_leftovers"] == 0, "Временные копии ключей удалены" if rep["tmp_leftovers"] == 0
         else f"Остались временные файлы: {rep['tmp_leftovers']} (удалятся автоматически в течение часа)")
    for s in rep["scans"]:
        if not s["exists"]:
            continue
        leaks = [f for f in s["found"] if not f["expected"]]
        expected = [f for f in s["found"] if f["expected"]]
        cut = " (проверка прервана по времени — не все файлы)" if s["cut"] else ""
        if leaks:
            line(False, f"{s['where']}: значения доступов найдены в файлах ({s['files']} проверено){cut}:")
            for f in leaks[:20]:
                out(f"         {f['path']}  — {f['secret']}")
        else:
            line(True if not s["cut"] else None, f"{s['where']}: значений не найдено ({s['files']} файлов){cut}")
        if expected:
            out(f"         + {len(expected)} файл(ов), собранных vault render — это ожидаемо, они защищены")
    out(f"   Искали {rep['secrets_checked']} скрытых значений во всех формах записи (как есть, base64, URL, построчно).")

    out("\n3. Маскирование вывода на настоящих доступах")
    sess = start_server()
    _, lst = _request("/api/cli/list", None, sess)
    tested = 0
    for g in lst["groups"]:
        if g["status"] == "closed" or not g["secrets"]:
            continue
        c, res = _request("/api/cli/secrets", {"group": g["name"], "action": "doctor",
                                               "detail": "проверка маскирования"}, sess)
        if c != 200:
            continue
        tmp = TempFiles()
        try:
            env, hidden, _ = build_env(res["secrets"], tmp)
            prog = ("import os,base64,sys\n"
                    "for k in sys.argv[1:]:\n"
                    "  v=os.environ[k]\n"
                    "  if k.endswith('_FILE') and os.path.isfile(v): v=open(v,encoding='utf-8',errors='replace').read()\n"
                    "  print(k, v); print(k, base64.b64encode(v.encode()).decode())\n")
            buf_o, buf_e = io.BytesIO(), io.BytesIO()
            names = list(env.keys())
            env["PYTHONIOENCODING"] = "utf-8"
            run_masked([sys.executable, "-c", prog, *names], env, hidden,
                       out_stream=buf_o, err_stream=buf_e)
            captured = buf_o.getvalue() + buf_e.getvalue()
            leaked = [h for h in hidden if (h.encode() if isinstance(h, str) else h).strip() in captured
                      and len(h) >= 6]
        finally:
            tmp.cleanup()
        tested += 1
        line(not leaked, f"{g['name']}: программа напечатала все значения — в выводе они "
                         + ("заменены на ***" if not leaked else f"НЕ скрыты ({len(leaked)})"))
    if not tested:
        line(None, "Нет активных проектов с доступами для проверки")

    out("\n4. Защита от Claude и от сети")
    sf = Path.home() / ".claude" / "settings.json"
    try:
        hooks = json.loads(sf.read_text("utf-8")).get("hooks", {}).get("PreToolUse", [])
        has = any("claude_hook.py" in (h.get("command", "") + " ".join(h.get("args", [])))
                  for e in hooks for h in e.get("hooks", []))
    except (OSError, ValueError):
        has = False
    line(has, "Хук Claude Code, запрещающий читать файлы с секретами, установлен" if has
         else "Хук Claude Code НЕ установлен — запустите install.ps1")
    md = Path.home() / ".claude" / "CLAUDE.md"
    rules = md.exists() and "ProjectVault:begin" in md.read_text("utf-8", "replace")
    line(rules, "Правила работы с секретами для Claude на месте" if rules else "Нет правил в ~/.claude/CLAUDE.md")
    ip = _lan_ip()
    if ip:
        try:
            with socket.create_connection((ip, core.PORT), timeout=1):
                reachable = True
        except OSError:
            reachable = False
        line(not reachable, f"Сейф недоступен из сети (адрес {ip}:{core.PORT} закрыт)" if not reachable
             else f"Сейф ДОСТУПЕН по сети {ip}:{core.PORT}!")
    line(None, "Шифрование диска (BitLocker): проверьте в «Параметры → Конфиденциальность и защита → Шифрование устройства»")

    out("")
    out("Итог: проблем не найдено." if not problems else f"Итог: найдено проблем: {problems} (помечены !!).")
    sys.exit(1 if problems else 0)


def c_backup(a):
    dest = Path(a.folder).expanduser().resolve()
    res = call("/api/cli/backup", {"dest": str(dest)})
    out(f"Копия сейфа сохранена: {res['path']}")
    out("Проверка: копия расшифровывается текущим мастер-паролем." if res["verified"]
        else "ВНИМАНИЕ: копию не удалось проверить расшифровкой.")
    out("Файл зашифрован — его можно хранить в облаке или на флешке. Без мастер-пароля он бесполезен.")


def _soft_call(path: str, body: dict | None = None) -> dict | None:
    """Запрос к сейфу, который не обязателен (сейф может быть заблокирован)."""
    if not _port_alive(core.PORT):
        return None
    sess = _session()
    if not sess:
        return None
    try:
        code, res = _request(path, body, sess, timeout=10)
    except (urllib.error.URLError, OSError):
        return None
    return res if code == 200 else None


def claude_slug(folder: Path) -> str:
    """Имя папки, под которым Claude Code хранит память проекта (~/.claude/projects/<slug>)."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def link_claude_memory(p: dict) -> str:
    """Память Claude по проекту живёт в Базе: ~/.claude/projects/<slug>/memory → projects/<id>/memory."""
    if os.name != "nt":
        return "память Claude: связка поддерживается только в Windows"
    target = Path(p["_dir"]) / "memory"
    target.mkdir(parents=True, exist_ok=True)
    link = Path.home() / ".claude" / "projects" / claude_slug(Path(p["folder"])) / "memory"
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(link) and not link.exists():  # связка осталась, а папка переехала
        os.rmdir(link)
    if link.exists() or link.is_symlink():
        try:
            if link.resolve() == target.resolve():
                return "память Claude уже хранится в Базе"
        except OSError:
            pass
        if link.is_dir() and not os.path.islink(link):
            for f in link.iterdir():  # перенести то, что Claude уже успел записать
                dst = target / f.name
                if not dst.exists():
                    shutil.move(str(f), str(dst))
            if any(link.iterdir()):
                return f"память Claude: в {link} остались файлы с теми же именами — перенесите вручную"
            link.rmdir()
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True, check=False)
    return "память Claude хранится в Базе" if r.returncode == 0 else f"память Claude: не удалось связать папки ({r.stdout.strip() or r.stderr.strip()})"


def link_module_rules(p: dict) -> str:
    """Правила модулей живут в Базе (projects/<id>/rules/), а Claude подхватывает их сам по путям из
    <папка кода>/.claude/rules — туда ставим связку. Правила, что уже лежат в папке кода, переезжают в Базу;
    git связку не замечает: отслеживаемые файлы видны по тем же путям."""
    if os.name != "nt":
        return "правила модулей: связка поддерживается только в Windows"
    target = Path(p["_dir"]) / "rules"
    target.mkdir(parents=True, exist_ok=True)
    link = Path(p["folder"]) / ".claude" / "rules"
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(link) and not link.exists():  # связка осталась, а папка переехала
        os.rmdir(link)
    if link.exists():
        try:
            if link.resolve() == target.resolve():
                return "правила модулей уже в Базе"
        except OSError:
            pass
        moved, clash = 0, []
        for f in link.iterdir():
            dst = target / f.name
            if dst.exists():
                if f.is_file() and dst.read_bytes() == f.read_bytes():
                    f.unlink()  # та же копия уже в Базе
                else:
                    clash.append(f.name)
                continue
            shutil.move(str(f), str(dst))
            moved += 1
        if clash:
            return f"правила модулей: в {link} и в Базе разные файлы с одинаковыми именами ({', '.join(clash)}) — сведите вручную"
        link.rmdir()
        if moved:
            out(f"  правила модулей: {moved} перенесено из папки кода в Базу")
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True, check=False)
    return ("правила модулей — в Базе, Claude подхватывает их по путям" if r.returncode == 0
            else f"правила модулей: не удалось связать папки ({r.stdout.strip() or r.stderr.strip()})")


LEGACY_MARK = "# Доступы этого проекта — только через «Сейф проектов» (vault)"


def c_init(a):
    pid = a.group.strip().lower()
    folder = Path(a.path).resolve() if a.path else Path.cwd().resolve()
    if not folder.is_dir():
        die(f"нет папки {folder}")
    if station.in_station(folder):
        die("это папка Базы, а не проекта: выполните vault init в папке с кодом проекта")
    try:
        p = station.create_project(pid, str(folder), title=a.title or "", client=a.client or "")
    except station.StationError as e:
        die(str(e))
    out(f"Проект «{p.get('title')}» ({pid}): библиотека в Базе — {p['_dir']}")
    res = _soft_call("/api/cli/ensure-group", {"group": p.get("vault_group") or pid, "section": a.section,
                                               "title": a.title or p.get("title"), "folder": str(folder)})
    out("  сейф: группа доступов «%s» %s" % (p.get("vault_group") or pid,
        ("создана" if res.get("created") else "на месте") if res else "— сейф закрыт, группа будет создана при первом vault ui/vault list"))
    code, _ = station.git(str(folder), "rev-parse", "--git-dir")
    if code == 0:
        added = exclude_add(folder, LOCAL_EXCLUDES)
        out(f"  git: личные исключения (.git/info/exclude){' +' + str(len(added)) if added else ' уже есть'}")
        _, gd = station.git(str(folder), "rev-parse", "--git-dir")
        hook = (folder / gd if not os.path.isabs(gd) else Path(gd)) / "hooks" / "pre-commit"
        py = Path(sys.executable).as_posix()
        script = (core.APP_DIR / "vault.py").as_posix()
        body = ("#!/bin/sh\n# ProjectVault: проверка коммита на секреты (локально, в репозиторий не попадает)\n"
                f"\"{py}\" \"{script}\" scan --staged || exit 1\n")
        if hook.exists() and "ProjectVault" not in hook.read_text("utf-8", "replace"):
            out(f"  в {hook} уже есть свой хук — добавьте в него строку: \"{py}\" \"{script}\" scan --staged || exit 1")
        else:
            hook.parent.mkdir(exist_ok=True)
            hook.write_text(body, "utf-8", newline="\n")
            out("  git: проверка коммитов на секреты (.git/hooks/pre-commit)")
    else:
        out("  git не найден в папке — после «git init» выполните vault init ещё раз")
    out("  " + link_claude_memory(p))
    out("  " + link_module_rules(p))
    left = []
    for name in (".vault.json", "CLAUDE.local.md", ".env.tpl"):
        f = folder / name
        if not f.exists():
            continue
        if name == ".vault.json" or (name == "CLAUDE.local.md" and f.read_text("utf-8", "replace").startswith(LEGACY_MARK)):
            f.unlink()
            out(f"  убран старый служебный файл {name}")
        else:
            left.append(name)
    if left:
        out("  в папке остались файлы прежней схемы: " + ", ".join(left) + " — уберите их из репозитория, если они наши")
    out("В репозиторий проекта ничего не попадает: .claude/ — локальная связка, исключена из git. Контекст для нейросети: vault context")


# ---------------------------------------------------------------- База

def _by(a) -> str:
    return (getattr(a, "by", None) or os.environ.get("VAULT_AGENT") or "").strip()


def c_projects(a):
    out(station.station_context())


RETRO_TRIGGER = re.compile(
    r"^\s*(контекст|ретро|ретроспектива)\s*[.!]*\s*$"
    r"|(сброс(им|ить|ь)?|очист(им|ить|и)|обнул(им|ить|и)|чист(им|ить))\s+(контекст|сесси[юя])", re.I)


def _hook_input() -> dict:
    """Claude передаёт хукам JSON в UTF-8; кодировка консоли Windows (cp1251) тут ни при чём."""
    raw = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read().encode()
    return json.loads(raw.decode("utf-8-sig") or "{}")


def _hook_output(event: str, text: str) -> None:
    sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}) + "\n")
    sys.stdout.flush()


def c_context(a):
    if a.prompt_hook:  # UserPromptSubmit: «контекст», «сбросим контекст» → сначала ретроспектива
        try:
            data = _hook_input()
            prompt = data.get("prompt", "").strip()
            # только короткая отдельная команда («контекст», «давай сбросим контекст»), а не упоминание в длинном тексте
            if len(prompt.split()) <= 6 and len(prompt) <= 60 and RETRO_TRIGGER.search(prompt):
                skill = station.root() / "skills" / "session-retro" / "SKILL.md"
                text = ("Пользователь собирается очистить сессию (не сжать, а стереть). Прежде чем ответить, проведи "
                        f"ретроспективу этой сессии по скилу session-retro ({skill}). Транскрипт сессии: "
                        f"{data.get('transcript_path', '—')}. Обнови память, журналы и библиотеки проектов, "
                        "инструкции агентов и скилов по замечаниям пользователя, оформи повторяющиеся действия в скилы. "
                        "В конце дай короткий отчёт по-русски: что изменено (файлы) и что предлагаешь, но не сделал, — "
                        "и скажи, что сессию можно очищать (/clear).")
                _hook_output("UserPromptSubmit", text)
        except Exception:  # noqa: BLE001
            pass
        sys.exit(0)
    if a.stop_hook:  # Stop-хук Claude: давно не было сводки в Базе — попросить записать (страховка); не ломает сессию
        try:
            reason = station.summary_nudge(_hook_input())
            if reason:
                sys.stdout.write(json.dumps({"decision": "block", "reason": reason}) + "\n")
                sys.stdout.flush()
        except Exception:  # noqa: BLE001
            pass
        sys.exit(0)
    if a.hook:  # SessionStart-хук Claude: JSON на входе, JSON на выходе; никогда не ломает запуск сессии
        try:
            data = _hook_input()
            text, _ = station.context_for(data.get("cwd") or os.getcwd(), skills=False)
            if text:
                _hook_output("SessionStart", text)
        except Exception:  # noqa: BLE001
            pass
        sys.exit(0)
    if a.g:
        out(station.project_context(current_project(a.g)))
        return
    text, _ = station.context_for(Path.cwd())
    out(text or "Эта папка не относится к Базе. Проекты: vault projects; зарегистрировать папку: vault init <код>")


def c_note(a):
    if a.g == "core" or (not a.g and not station.project_for_path(Path.cwd()) and station.in_station(Path.cwd())):
        p = station.core_entity()  # в папке Базы — журнал ядра
    else:
        p = current_project(a.g)
    try:
        station.note_add(p, " ".join(a.text), _by(a))
    except station.StationError as e:
        die(str(e))
    out("Записано в журнал ядра." if p["id"] == "core" else f"Записано в журнал {p['id']}.")


def c_check(a):
    p = current_project(a.g)
    names = a.names or list((p.get("checks") or {}).keys())
    if not names:
        die(f"у проекта {p['id']} нет проверок (checks в {p['_dir']}\\project.json)")
    failed = 0
    for n in names:
        try:
            ok, tail = station.run_check(p, n)
        except station.StationError as e:
            die(str(e))
        out(("✓ " if ok else "✗ ") + n + ("" if ok and "незакоммичен" not in tail else "\n" + tail))
        failed += 0 if ok else 1
    sys.exit(1 if failed else 0)


def c_do(a):
    p = current_project(a.g)
    by = _by(a)
    try:
        fails = station.gate_failures(p, a.action, by)
        script = station.action_script(p, a.action)
    except station.StationError as e:
        die(str(e))
        return
    if fails:
        out(f"Действие «{a.action}» {'было бы ' if a.dry_run else ''}остановлено:")
        for f in fails:
            out("  ✗ " + f)
        if not a.dry_run:
            sys.exit(3)
        out("(--dry-run: сценарий запускается в режиме проверки)")
    cfg = p["actions"][a.action]
    st = station.code_state(p["folder"])
    done = station.load_state(p["id"]).get("actions", {})
    last = done.get(a.action, {})
    env = {"VAULT_PROJECT": p["id"], "VAULT_PROJECT_DIR": p["_dir"], "VAULT_FOLDER": p["folder"],
           "VAULT_COMMIT": st.get("commit") or "", "VAULT_LAST_COMMIT": last.get("commit") or "",
           "VAULT_DRY_RUN": "1" if a.dry_run else "", "VAULT_PY": sys.executable}
    for name, info in done.items():  # VAULT_LAST_DEPLOY и т.п. — коммит последнего успешного запуска каждого действия
        env["VAULT_LAST_" + re.sub(r"\W", "_", name.upper())] = info.get("commit") or ""
    hidden: list = []
    tmp = None
    names = [n.upper() for n in cfg.get("secrets") or []]
    if names:
        secrets = fetch([p.get("vault_group") or p["id"]], "do", f"{a.action}: {script.name}", names)
        tmp = TempFiles()
        senv, hidden, _ = build_env(secrets, tmp)
        env.update(senv)
    ext = script.suffix.lower()
    argv = ([sys.executable, str(script)] if ext == ".py" else
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)] if ext == ".ps1" else
            ["cmd", "/c", str(script)] if ext in (".cmd", ".bat") else [str(script)])
    try:
        code = run_masked(argv, env, hidden, cwd=p["folder"])
    finally:
        if tmp:
            tmp.cleanup()
    if not a.dry_run:
        commit = (st.get("commit") or "")[:7]
        if code == 0:
            station.record_action(p["id"], a.action, st.get("commit"), by)
            station.note_add(p, f"vault do {a.action}: коммит {commit} — успешно", by or "база")
        else:
            station.note_add(p, f"vault do {a.action}: коммит {commit} — ОШИБКА (код {code})", by or "база")
    sys.exit(code)


def c_claim(a):
    p = current_project(a.g)
    try:
        station.claim(p["id"], _by(a), a.task or "")
    except station.StationError as e:
        die(str(e))
    out(f"Проект {p['id']} занят: {_by(a)}. Освободить: vault release")


def c_release(a):
    p = current_project(a.g)
    try:
        done = station.release(p["id"], _by(a), a.force)
    except station.StationError as e:
        die(str(e))
        return
    out(f"Проект {p['id']} освобождён." if done else f"Проект {p['id']} и так свободен.")


def _to_recycle_bin(path: Path) -> bool:
    """Удалить в Корзину (можно восстановить), без окон подтверждения."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW(None, FO_DELETE, str(path) + "\0", None,
                         FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not path.exists()


def c_legacy(a):
    """Старые копии сейфа (до переезда в папку Базы): показать или убрать в Корзину."""
    items = [Path(p).parent for p in core.legacy_vaults()]
    if not items:
        out("Старых копий сейфа нет.")
        return
    out("Старые копии сейфа (рабочий сейф — " + str(core.data_dir()) + "):")
    for d in items:
        out(f"  {d}")
    if not a.remove:
        out("Убрать их в Корзину: vault legacy --remove")
        return
    current = core.data_dir() / "vault.enc"
    if not current.is_file() or not (core.data_dir() / "backups").is_dir():
        die("рабочий сейф или его резервные копии не найдены — старые копии не трогаю")
    for d in items:
        if not d.exists():
            out(f"  {d}: уже нет")  # одна и та же «песочница» Claude видна под двумя адресами
            continue
        out(f"  {d}: " + ("в Корзине" if _to_recycle_bin(d) else "не удалось (папка занята?)"))


def c_sync(a):
    home = Path.home()
    # память Claude для сессий в папке Базы (оркестратор) — в ядре: core/memory
    out("  ядро: " + link_claude_memory({"_dir": str(station.core_dir()), "folder": str(station.root())}))
    sk_dir = home / ".claude" / "skills"
    sk_dir.mkdir(parents=True, exist_ok=True)
    for s in station.skills():
        src = Path(s["path"]).parent
        dst = sk_dir / src.name
        if dst.exists():
            try:
                same = dst.resolve() == src.resolve()
            except OSError:
                same = False
            out(f"  скил {src.name}: " + ("подключён" if same else f"в {dst} уже есть свой — пропущен"))
            continue
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)], capture_output=True, text=True, check=False)
        out(f"  скил {src.name}: " + ("подключён к Claude" if r.returncode == 0 else "не удалось подключить"))
    ag_dir = home / ".claude" / "agents"
    ag_dir.mkdir(parents=True, exist_ok=True)
    for ag in station.agents():
        src = Path(ag["path"])
        dst = ag_dir / src.name
        if dst.exists() and "station: true" not in dst.read_text("utf-8", "replace"):
            out(f"  агент {src.stem}: в {dst} уже есть свой — пропущен")
            continue
        shutil.copy2(src, dst)
        out(f"  агент {src.stem}: подключён к Claude")
    done = station.sync_rules(home)
    out("  общие правила (core/rules.md): " + (", ".join(done) if done else "ни одна нейросеть не найдена"))
    for tool in (".codex", ".gemini"):
        if not (home / tool).is_dir():
            out(f"  {tool[1:].capitalize()}: не установлен (после установки повторите vault sync)")
    if not station.skills() and not station.agents():
        out("В Базе пока нет скилов и агентов (папки skills/, agents/).")


# ---------------------------------------------------------------- разбор аргументов

def main(argv: list[str]) -> None:
    if "--" in argv:
        i = argv.index("--")
        argv, rest = argv[:i], argv[i + 1:]
    else:
        rest = []
    if not argv or argv[0] in ("-h", "--help", "help"):
        out(HELP)
        return
    p = argparse.ArgumentParser(prog="vault", add_help=False)
    sub = p.add_subparsers(dest="cmd")

    def sp(name, **kw):
        x = sub.add_parser(name, add_help=False, **kw)
        x.add_argument("-g", help="проект")
        return x

    sp("ui")
    sp("status")
    x = sp("list"); x.add_argument("--all", action="store_true")
    x = sp("init"); x.add_argument("group"); x.add_argument("--section", default="project",
                                                           choices=list(core.SECTIONS))
    x.add_argument("--title"); x.add_argument("--path"); x.add_argument("--client")
    sp("projects")
    x = sp("context"); x.add_argument("--hook", action="store_true")
    x.add_argument("--prompt-hook", dest="prompt_hook", action="store_true")
    x.add_argument("--stop-hook", dest="stop_hook", action="store_true")
    x = sp("note"); x.add_argument("text", nargs="+"); x.add_argument("--by")
    x = sp("check"); x.add_argument("names", nargs="*")
    x = sp("do"); x.add_argument("action"); x.add_argument("--dry-run", action="store_true"); x.add_argument("--by")
    x = sp("claim"); x.add_argument("--by"); x.add_argument("--task")
    x = sp("release"); x.add_argument("--by"); x.add_argument("--force", action="store_true")
    sp("sync")
    x = sp("legacy"); x.add_argument("--remove", action="store_true")
    x = sp("run"); x.add_argument("--only")
    x = sp("render"); x.add_argument("template"); x.add_argument("output")
    x = sp("ssh"); x.add_argument("server")
    x = sp("push"); x.add_argument("template", nargs="?"); x.add_argument("--server", required=True)
    x.add_argument("--to", required=True); x.add_argument("--mode", default="600")
    x.add_argument("--from-secret", dest="from_secret")
    x = sp("pipe"); x.add_argument("name")
    x = sp("gen"); x.add_argument("name"); x.add_argument("--field"); x.add_argument("--type", default="token",
                                                                                   choices=list(core.TYPES))
    x.add_argument("--length", type=int, default=32); x.add_argument("--symbols", action="store_true")
    x = sp("scan"); x.add_argument("--staged", action="store_true"); x.add_argument("paths", nargs="*")
    x = sp("protect"); x.add_argument("files", nargs="+")
    x = sp("doctor"); x.add_argument("--time", type=int, default=90)
    x = sp("backup"); x.add_argument("folder")

    try:
        a = p.parse_args(argv)
    except SystemExit:
        out(HELP)
        sys.exit(2)
    handlers = {"ui": c_ui, "status": c_status, "list": c_list, "init": c_init, "render": c_render,
                "push": c_push, "scan": c_scan, "protect": c_protect, "doctor": c_doctor,
                "backup": c_backup, "projects": c_projects, "context": c_context, "note": c_note,
                "check": c_check, "do": c_do, "claim": c_claim, "release": c_release, "sync": c_sync,
                "legacy": c_legacy}
    with_rest = {"run": c_run, "ssh": c_ssh, "pipe": c_pipe, "gen": c_gen}
    if a.cmd in with_rest:
        with_rest[a.cmd](a, rest)
    elif a.cmd in handlers:
        if rest:
            die(f"команда {a.cmd} не принимает «--»")
        handlers[a.cmd](a)
    else:
        out(HELP)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    main(sys.argv[1:])
