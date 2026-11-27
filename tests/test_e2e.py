"""Сквозная проверка: сервер + интерфейсный API + команды vault + хук.

Запуск: .venv\\Scripts\\python.exe tests\\test_e2e.py
Работает во временной папке и на отдельном порту — настоящий сейф не трогает.
"""
import base64
import http.cookiejar
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
PY = sys.executable
TMP = Path(tempfile.mkdtemp(prefix="pv-test-"))
PORT = "47899"
(TMP / "station").mkdir()
(TMP / "home").mkdir()
ENV = dict(os.environ, VAULT_HOME=str(TMP / "data"), VAULT_PORT=PORT, PYTHONIOENCODING="utf-8",
           VAULT_STATION=str(TMP / "station"), USERPROFILE=str(TMP / "home"), HOME=str(TMP / "home"))
BASE = f"http://127.0.0.1:{PORT}"
TOKEN = "tok_" + "Zx9" * 10  # «секрет», который нигде не должен появиться
PASSWORD = "Pa55-word-very-secret"
FAILS = []


def check(cond, what):
    print(("  ok   " if cond else "  FAIL ") + what)
    if not cond:
        FAILS.append(what)


jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def ui(path, body=None, headers=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                                 method="POST" if body is not None else "GET")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-PV", "1")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with opener.open(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, {}


def vault(*args, cwd=None, inp=None):
    r = subprocess.run([PY, str(APP / "vault.py"), *args], cwd=cwd or TMP, env=ENV, capture_output=True,
                       input=inp)
    return r.returncode, r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")


def hook(tool, tool_input, cwd):
    r = subprocess.run([PY, str(APP / "claude_hook.py")], env=ENV, capture_output=True,
                       input=json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)}).encode())
    return r.returncode


def main():
    print("Сервер:")
    code, outp = vault("status")
    check(code == 0 and "не создан" in outp, "сервер стартует сам, сейф ещё не создан")

    print("Интерфейс:")
    check(ui("/api/setup", {"password": "short"})[0] == 400, "короткий мастер-пароль отклонён")
    check(ui("/api/setup", {"password": PASSWORD})[0] == 200, "сейф создан")
    st, r = ui("/api/group/save", {"title": "Магазин Acme", "name": "acme", "section": "project"})
    check(st == 200, "проект создан")
    gid = r["group"]["id"]
    key_pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAAB3NzaC1yc2EAAAADAQABAAABAQDfakekeyline1234567890\n-----END OPENSSH PRIVATE KEY-----\n"  # vault-scan: ignore (поддельный)
    for body in [
        {"name": "STRIPE_KEY", "type": "token", "values": {"value": TOKEN}},
        {"name": "DB", "type": "password", "values": {"login": "acme_user", "password": PASSWORD + "db"}},
        {"name": "PROD", "type": "server", "values": {"host": "203.0.113.5", "user": "deploy",
                                                     "private_key": base64.b64encode(key_pem.encode()).decode()}},
    ]:
        st, r = ui("/api/secret/save", dict(body, group_id=gid))
        check(st == 200, f"секрет {body['name']} добавлен")
    st, r = ui("/api/groups", {})
    dump = json.dumps(r)
    check(TOKEN not in dump and PASSWORD + "db" not in dump, "список групп не содержит секретных значений")
    check("acme_user" in dump, "открытое поле (логин) видно")

    print("Безопасность HTTP:")
    st, _ = ui("/api/groups", {}, {"Origin": "http://evil.example"})
    check(st == 403, "чужой Origin отклонён")
    req = urllib.request.Request(BASE + "/api/state", headers={"Host": "evil.example:" + PORT})
    try:
        urllib.request.urlopen(req)
        check(False, "чужой Host отклонён")
    except urllib.error.HTTPError as e:
        check(e.code == 403, "чужой Host отклонён")
    st, _ = urllib.request.urlopen(BASE + "/api/state").status, None
    fresh = urllib.request.build_opener()
    rq = urllib.request.Request(BASE + "/api/secret/reveal", data=b"{}", method="POST",
                                headers={"Content-Type": "application/json", "X-PV": "1"})
    try:
        fresh.open(rq)
        check(False, "без сессии reveal недоступен")
    except urllib.error.HTTPError as e:
        check(e.code == 401, "без сессии (другой браузер) reveal недоступен")
    data_file = (TMP / "data" / "vault.enc").read_text()
    check(TOKEN not in data_file and "acme" not in data_file, "файл сейфа зашифрован")

    print("Команды vault:")
    code, outp = vault("list")
    check(code == 0 and "acme" in outp and "STRIPE_KEY" in outp and TOKEN not in outp, "vault list — только названия")
    code, outp = vault("list", "-g", "acme")
    check("DB_LOGIN" in outp and "acme_user" in outp and TOKEN not in outp, "vault list -g — переменные, без значений")

    proj = TMP / "proj"
    proj.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    code, outp = vault("init", "acme", cwd=proj)
    check(code == 0 and (TMP / "station" / "projects" / "acme" / "project.json").exists(), "vault init привязал папку (в станции)")
    git_st = subprocess.run(["git", "status", "--porcelain"], cwd=proj, capture_output=True, text=True).stdout.strip()
    check(sorted(x.name for x in proj.iterdir()) == [".claude", ".git"] and git_st == "",
          "в репозиторий проекта ничего не попадает: только связка .claude/rules, исключённая из git")
    check(".env" in (proj / ".git" / "info" / "exclude").read_text(), "личные исключения git настроены")
    check((proj / ".git" / "hooks" / "pre-commit").exists(), "pre-commit хук установлен")

    code, outp = vault("run", "--", PY, "-c", "import os;print('T=' + os.environ['STRIPE_KEY']);"
                                              "print(len(os.environ['STRIPE_KEY']))", cwd=proj)
    check(code == 0 and "T=***" in outp and TOKEN not in outp and str(len(TOKEN)) in outp,
          "vault run: секрет доступен программе, но в выводе замаскирован")
    code, outp = vault("run", "--", PY, "-c", "import os,base64;print(base64.b64encode(os.environ['STRIPE_KEY'].encode()).decode())", cwd=proj)
    check(base64.b64encode(TOKEN.encode()).decode() not in outp, "маскируется и base64-вариант")
    code, outp = vault("run", "--", PY, "-c",
                       "import os;print(open(os.environ['PROD_KEY_FILE']).read())", cwd=proj)
    check("fakekeyline" not in outp, "содержимое файла-ключа маскируется")
    code, outp = vault("run", "--", PY, "-c", "import sys;sys.stdout.write('ab');sys.stdout.flush();"
                                              "sys.stdout.write('" + TOKEN[:10] + "');sys.stdout.flush();"
                                              "import time;time.sleep(0.05);sys.stdout.write('" + TOKEN[10:] + "\\n')", cwd=proj)
    check(TOKEN not in outp and TOKEN[10:] not in outp, "секрет, разорванный между кусками вывода, тоже маскируется")
    code, _ = vault("run", "--", PY, "-c", "import sys;sys.exit(7)", cwd=proj)
    check(code == 7, "код выхода команды передаётся")

    (proj / "config.tpl").write_text("key={{STRIPE_KEY}}\nuser={{DB_LOGIN}}\n", "utf-8")
    code, outp = vault("render", "config.tpl", "config.ini", cwd=proj)
    check(code == 0 and (proj / "config.ini").read_text("utf-8") == f"key={TOKEN}\nuser=acme_user\n",
          "vault render собрал конфиг")
    check(TOKEN not in outp, "render не печатает значения")
    check("/config.ini" in (proj / ".git" / "info" / "exclude").read_text(), "собранный файл исключён из git (локально)")
    (proj / "bad.tpl").write_text("x={{NOPE}}", "utf-8")
    code, outp = vault("render", "bad.tpl", "bad.out", cwd=proj)
    check(code != 0 and "NOPE" in outp, "неизвестное имя в шаблоне — понятная ошибка")

    code, outp = vault("pipe", "STRIPE_KEY", "--", PY, "-c", "import sys;d=sys.stdin.read();print(len(d))", cwd=proj)
    check(code == 0 and str(len(TOKEN)) in outp, "vault pipe передаёт значение в stdin")

    code, outp = vault("gen", "API_SECRET", "--length", "40", cwd=proj)
    check(code == 0 and "сохранено" in outp, "vault gen создал новый секрет")
    code, outp = vault("gen", "API_SECRET", "--", PY, "-c", "import sys;sys.exit(1)", cwd=proj)
    check(code == 1 and "НЕ сохранено" in outp, "vault gen с упавшей командой не меняет значение")
    code, outp = vault("run", "--only", "API_SECRET", "--", PY, "-c", "import os;print(len(os.environ['API_SECRET']))", cwd=proj)
    check("40" in outp, "сгенерированное значение доступно через run")

    print("Проверка коммитов:")
    (proj / "leak.py").write_text(f"KEY = '{TOKEN}'\n", "utf-8")
    subprocess.run(["git", "add", "leak.py"], cwd=proj, check=True)
    code, outp = vault("scan", "--staged", cwd=proj)
    check(code == 1 and "STRIPE_KEY" in outp and TOKEN not in outp, "scan находит значение из сейфа в коммите")
    (proj / "leak.py").write_text("print('hi')\n", "utf-8")
    subprocess.run(["git", "add", "leak.py"], cwd=proj, check=True)
    code, outp = vault("scan", "--staged", cwd=proj)
    check(code == 0, "чистый коммит проходит")

    print("Хук Claude:")
    check(hook("Read", {"file_path": str(proj / "config.ini")}, proj) == 2, "Read собранного конфига заблокирован")
    check(hook("Bash", {"command": "cat config.ini"}, proj) == 2, "cat config.ini заблокирован")
    check(hook("PowerShell", {"command": f"Get-Content '{proj / 'config.ini'}'"}, TMP) == 2, "Get-Content по полному пути заблокирован")
    check(hook("Read", {"file_path": str(TMP / "data" / "vault.enc")}, proj) == 2, "папка сейфа заблокирована")
    check(hook("Bash", {"command": "type %LOCALAPPDATA%\\ProjectVault\\session.json"}, proj) == 2, "session.json заблокирован")
    check(hook("Read", {"file_path": str(proj / ".env")}, proj) == 2, ".env заблокирован")
    check(hook("Bash", {"command": "cat .env.production"}, proj) == 2, "cat .env.production заблокирован")
    check(hook("Read", {"file_path": str(proj / ".env.tpl")}, proj) == 0, ".env.tpl разрешён")
    check(hook("Read", {"file_path": str(proj / "config.tpl")}, proj) == 0, "шаблон разрешён")
    check(hook("Bash", {"command": "vault render config.tpl config.ini"}, proj) == 0, "vault render разрешён")
    check(hook("Bash", {"command": "git status"}, proj) == 0, "обычные команды разрешены")
    check(hook("Bash", {"command": "cat ~/.ssh/id_ed25519.key"}, proj) == 2, "*.key заблокирован")

    print("Проверка надёжности и копии:")
    code, outp = vault("doctor", "--time", "15", cwd=proj)
    check("заменены на ***" in outp and "Журнал действий не содержит" in outp, "vault doctor: маскирование и журнал в порядке")
    check("проверено расшифровкой" in outp and TOKEN not in outp, "vault doctor: копии проверены, значений в отчёте нет")
    bdir = TMP / "usb"
    bdir.mkdir()
    code, outp = vault("backup", str(bdir), cwd=proj)
    check(code == 0 and "расшифровывается" in outp and any(bdir.glob("projectvault-*.enc")), "vault backup делает проверенную копию")

    print("Закрытие проекта и блокировка:")
    ui("/api/group/save", {"id": gid, "title": "Магазин Acme", "name": "acme", "section": "project", "status": "closed"})
    code, outp = vault("run", "--", PY, "-c", "print(1)", cwd=proj)
    check(code != 0 and "закрыт" in outp, "закрытый проект не выдаёт доступы")
    ui("/api/lock", {})
    code, outp = vault("list", cwd=proj)
    check(code == 3 and "заблокирован" in outp, "заблокированный сейф ничего не выдаёт")
    st, _ = ui("/api/unlock", {"password": "wrong-password"})
    check(st == 403, "неверный пароль отклонён")
    st, _ = ui("/api/unlock", {"password": PASSWORD})
    check(st == 200, "верный пароль открывает сейф")
    st, r = ui("/api/audit", {})
    check(any(i["action"] == "run" for i in r["items"]), "журнал записывает использование")
    check(TOKEN not in json.dumps(r), "журнал не содержит значений")

    print("Ярлык перезапускает устаревший сервер:")
    sess_file = TMP / "data" / "session.json"
    pid0 = json.loads(sess_file.read_text())["pid"]
    ui_cmd = ("import webbrowser, vault; webbrowser.open = lambda u: None; {}vault.c_ui(None)")
    def run_ui(patch=""):
        r = subprocess.run([PY, "-c", ui_cmd.format(patch)], cwd=APP, env=ENV, capture_output=True,
                           text=True, encoding="utf-8")
        return r.returncode, r.stdout + r.stderr
    code, outp = run_ui()
    check(code == 0 and json.loads(sess_file.read_text())["pid"] == pid0, "сервер на свежем коде не трогается")
    code, outp = run_ui("vault.core.code_stamp = lambda: 'новый'; ")
    pid1 = json.loads(sess_file.read_text())["pid"]
    check(code == 0 and pid1 != pid0 and "перезапущен" in outp, "сервер на старом коде перезапущен")
    _, outp = vault("status", cwd=proj)
    check("заблокирован" in outp, "после перезапуска сейф заблокирован")


try:
    main()
finally:
    sess = TMP / "data" / "session.json"
    if sess.exists():
        pid = json.loads(sess.read_text())["pid"]
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    time.sleep(0.5)
    shutil.rmtree(TMP, ignore_errors=True)
    print()
    print("ВСЁ ПРОШЛО" if not FAILS else f"ОШИБКИ: {len(FAILS)}")
    sys.exit(1 if FAILS else 0)
